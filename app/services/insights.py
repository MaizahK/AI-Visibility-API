"""Aggregate insights for the AI Search Visibility dashboard.

Everything here is computed in Python over a profile's ``DiscoveredQuery`` rows
rather than in SQL, because the interesting fields (``cited_domains``) are JSON
arrays and the per-profile row count is small (a few dozen queries) -- an
in-memory pass is simpler and just as fast as coaxing SQLite's json_each() into
a portable aggregate query.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from app.models import DiscoveredQuery, PipelineRun

_TOP_N = 5


def _humanize_domain(domain: str) -> str:
    """clearscope.io -> Clearscope; surferseo.com -> Surferseo"""
    label = domain.split(".")[0].replace("-", " ")
    return label.title()


def compute_profile_insights(profile) -> dict[str, Any]:
    queries: list[DiscoveredQuery] = DiscoveredQuery.query.filter_by(profile_uuid=profile.uuid).all()
    total_queries = len(queries)

    total_mentions = sum(1 for q in queries if q.domain_visible)
    total_search_volume = sum(q.estimated_search_volume for q in queries)
    total_visible_volume = sum(q.estimated_search_volume for q in queries if q.domain_visible)

    domain_counts: Counter[str] = Counter()
    for q in queries:
        domain_counts.update(q.cited_domains or [])

    tracked_domains = {profile.domain, *(profile.competitors or [])}

    top_source_domains = [
        {"domain": domain, "count": count}
        for domain, count in domain_counts.most_common()
        if domain not in tracked_domains
    ][:_TOP_N]

    top_brand_entities = [
        {"domain": domain, "name": _humanize_domain(domain), "count": domain_counts.get(domain, 0)}
        for domain in ([profile.domain, *(profile.competitors or [])])
        if domain_counts.get(domain, 0) > 0
    ]
    top_brand_entities.sort(key=lambda item: item["count"], reverse=True)
    top_brand_entities = top_brand_entities[:_TOP_N]

    share_of_voice = []
    for domain in [profile.domain, *(profile.competitors or [])]:
        pct = round((domain_counts.get(domain, 0) / total_queries) * 100) if total_queries else 0
        share_of_voice.append(
            {
                "domain": domain,
                "name": _humanize_domain(domain),
                "is_you": domain == profile.domain,
                "pct": pct,
            }
        )
    share_of_voice.sort(key=lambda item: item["pct"], reverse=True)

    return {
        "total_mentions": total_mentions,
        "total_search_volume": total_search_volume,
        "total_visible_volume": total_visible_volume,
        "total_queries": total_queries,
        "top_source_domains": top_source_domains,
        "top_brand_entities": top_brand_entities,
        "share_of_voice": share_of_voice,
        "avg_opportunity_score_delta_pct": _compute_opportunity_delta(profile.uuid),
    }


def _compute_opportunity_delta(profile_uuid: str) -> float | None:
    """Percentage-point change in average opportunity score between the two most
    recent runs that produced scored queries, or None if there's no prior run to
    compare against."""
    runs = (
        PipelineRun.query.filter_by(profile_uuid=profile_uuid)
        .filter(PipelineRun.queries_scored > 0)
        .order_by(PipelineRun.started_at.desc())
        .limit(2)
        .all()
    )
    if len(runs) < 2:
        return None

    latest_avg = _avg_opportunity_for_run(runs[0].uuid)
    previous_avg = _avg_opportunity_for_run(runs[1].uuid)
    if latest_avg is None or previous_avg is None:
        return None
    return round((latest_avg - previous_avg) * 100, 1)


def _avg_opportunity_for_run(run_uuid: str) -> float | None:
    rows = DiscoveredQuery.query.filter_by(run_uuid=run_uuid).all()
    if not rows:
        return None
    return sum(r.opportunity_score for r in rows) / len(rows)
