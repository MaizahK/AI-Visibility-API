"""Pipeline orchestrator.

Coordinates the three agents in sequence (Discovery -> Scoring -> Recommendation)
for a single business profile. Failures are isolated per-item where possible:
if Agent 2 fails for one query, the rest continue; only a total discovery
failure (Agent 1) or zero successfully-scored queries fails the whole run.
"""
from __future__ import annotations

import logging

from app.agents import ContentRecommendationAgent, QueryDiscoveryAgent, VisibilityScoringAgent
from app.extensions import db
from app.models import ContentRecommendation, DiscoveredQuery, PipelineRun
from app.models.base import utcnow
from app.services.scoring_formula import compute_opportunity_score
from app.services.search_data import SearchDataProvider

logger = logging.getLogger("app.services.pipeline")

GAP_QUERY_LIMIT_FOR_RECOMMENDATIONS = 8
MAX_SCORE_HISTORY = 20


class _RunLoggerAdapter(logging.LoggerAdapter):
    """Prefixes every log line with the pipeline run's UUID as a correlation ID,
    so a run's discovery/scoring/recommendation log lines can be grepped together."""

    def process(self, msg, kwargs):
        return f"[run={self.extra['run_uuid']}] {msg}", kwargs


class PipelineOrchestrator:
    def __init__(self, config):
        mock_mode = config["AI_MOCK_MODE"]
        api_key = config["ANTHROPIC_API_KEY"]
        self.discovery_agent = QueryDiscoveryAgent(config["DISCOVERY_MODEL"], api_key, mock_mode)
        self.scoring_agent = VisibilityScoringAgent(config["SCORING_MODEL"], api_key, mock_mode)
        self.recommendation_agent = ContentRecommendationAgent(
            config["RECOMMENDATION_MODEL"], api_key, mock_mode
        )
        self.search_data = SearchDataProvider(config["DATAFORSEO_LOGIN"], config["DATAFORSEO_PASSWORD"])
        self.max_queries = config["PIPELINE_MAX_QUERIES"]

    def run(self, profile) -> PipelineRun:
        run = PipelineRun(profile_uuid=profile.uuid, status="running")
        db.session.add(run)
        db.session.commit()

        run_logger = _RunLoggerAdapter(logger, {"run_uuid": run.uuid})
        tokens_total = 0
        profile_dict = profile.to_dict()

        # --- Agent 1: Query Discovery -------------------------------------------------
        try:
            queries, tokens = self.discovery_agent.discover(profile_dict)
            tokens_total += tokens
        except Exception as exc:  # total discovery failure is fatal for the run
            run_logger.exception("Discovery agent failed for profile %s", profile.uuid)
            run.status = "failed"
            run.error_message = f"discovery_failed: {exc}"
            run.completed_at = utcnow()
            db.session.commit()
            return run

        queries = queries[: self.max_queries]
        run.queries_discovered = len(queries)

        # --- Agent 2: Visibility Scoring (per-query, failure isolated) -----------------
        scored_rows: list[DiscoveredQuery] = []
        for q in queries:
            try:
                metrics = self.search_data.get_metrics(q["query_text"])
                visibility, tokens = self.scoring_agent.score_visibility(
                    profile_dict, q["query_text"], q["intent_type"]
                )
                tokens_total += tokens

                opportunity_score = compute_opportunity_score(
                    estimated_search_volume=metrics["estimated_search_volume"],
                    competitive_difficulty=metrics["competitive_difficulty"],
                    domain_visible=visibility["domain_visible"],
                    visibility_position=visibility["visibility_position"],
                    intent_type=q["intent_type"],
                )

                row = DiscoveredQuery(
                    profile_uuid=profile.uuid,
                    run_uuid=run.uuid,
                    query_text=q["query_text"],
                    intent_type=q["intent_type"],
                    estimated_search_volume=metrics["estimated_search_volume"],
                    competitive_difficulty=metrics["competitive_difficulty"],
                    opportunity_score=opportunity_score,
                    domain_visible=visibility["domain_visible"],
                    visibility_position=visibility["visibility_position"],
                    visibility_status="visible" if visibility["domain_visible"] else "not_visible",
                    visibility_reasoning=visibility["reasoning"],
                    cited_domains=visibility["cited_domains"],
                    score_history=[opportunity_score],
                )
                db.session.add(row)
                scored_rows.append(row)
            except Exception as exc:
                run_logger.warning("Skipping query %r after scoring failure: %s", q["query_text"], exc)
                continue

        db.session.commit()
        run.queries_scored = len(scored_rows)

        # --- Agent 3: Content Recommendations ------------------------------------------
        gap_rows = sorted(
            (r for r in scored_rows if not r.domain_visible),
            key=lambda r: r.opportunity_score,
            reverse=True,
        )[:GAP_QUERY_LIMIT_FOR_RECOMMENDATIONS]
        gap_dicts = [
            {"uuid": r.uuid, "opportunity_score": r.opportunity_score, "query_text": r.query_text}
            for r in gap_rows
        ]

        recommendations = []
        try:
            recommendations, tokens = self.recommendation_agent.recommend(profile_dict, gap_dicts)
            tokens_total += tokens
        except Exception as exc:
            run_logger.warning("Recommendation agent failed entirely: %s", exc)

        for rec in recommendations:
            target_uuids = rec.get("target_query_uuids") or []
            primary_query_uuid = target_uuids[0] if target_uuids else None
            db.session.add(
                ContentRecommendation(
                    profile_uuid=profile.uuid,
                    query_uuid=primary_query_uuid,
                    run_uuid=run.uuid,
                    content_type=rec["content_type"],
                    title=rec["title"],
                    rationale=rec["rationale"],
                    target_keywords=rec["target_keywords"],
                    priority=rec["priority"],
                )
            )

        run.recommendations_generated = len(recommendations)
        run.tokens_used = tokens_total
        run.completed_at = utcnow()

        if not scored_rows:
            run.status = "failed"
            run.error_message = run.error_message or "all_queries_failed_scoring"
        elif len(scored_rows) < len(queries):
            run.status = "partial"
        else:
            run.status = "completed"

        profile.status = "active"
        db.session.commit()
        return run

    def recheck_query(self, query: DiscoveredQuery, profile) -> DiscoveredQuery:
        """Re-run Agent 2 only for a single already-discovered query."""
        metrics = self.search_data.get_metrics(query.query_text)
        visibility, _tokens = self.scoring_agent.score_visibility(
            profile.to_dict(), query.query_text, query.intent_type
        )
        opportunity_score = compute_opportunity_score(
            estimated_search_volume=metrics["estimated_search_volume"],
            competitive_difficulty=metrics["competitive_difficulty"],
            domain_visible=visibility["domain_visible"],
            visibility_position=visibility["visibility_position"],
            intent_type=query.intent_type,
        )
        query.estimated_search_volume = metrics["estimated_search_volume"]
        query.competitive_difficulty = metrics["competitive_difficulty"]
        query.opportunity_score = opportunity_score
        query.score_history = ((query.score_history or []) + [opportunity_score])[-MAX_SCORE_HISTORY:]
        query.domain_visible = visibility["domain_visible"]
        query.visibility_position = visibility["visibility_position"]
        query.visibility_status = "visible" if visibility["domain_visible"] else "not_visible"
        query.visibility_reasoning = visibility["reasoning"]
        query.cited_domains = visibility["cited_domains"]
        db.session.commit()
        return query

    @staticmethod
    def build_run_summary(run: PipelineRun) -> dict:
        top_queries = (
            DiscoveredQuery.query.filter_by(run_uuid=run.uuid)
            .order_by(DiscoveredQuery.opportunity_score.desc())
            .limit(3)
            .all()
        )
        recommendations = ContentRecommendation.query.filter_by(run_uuid=run.uuid).all()

        summary = run.to_dict()
        summary["top_opportunity_queries"] = [q.to_dict() for q in top_queries]
        summary["recommendations"] = [r.to_dict() for r in recommendations]
        return summary
