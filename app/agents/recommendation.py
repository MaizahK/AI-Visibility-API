"""Agent 3 -- Content Recommendation Agent.

Given the top-scoring queries where the target domain is NOT currently
visible, generates 3-5 specific, actionable content recommendations.
"""
from __future__ import annotations

import logging
from typing import Any

from app.agents.base import AgentError, BaseAgent

logger = logging.getLogger("app.agents.recommendation")

SYSTEM_PROMPT = """You are the Content Recommendation Agent inside an AI-visibility \
intelligence platform. You are given a list of high-opportunity buyer questions where the \
target business currently does NOT appear in AI-generated answers. Your job is to recommend \
concrete pieces of content that would close that gap.

Constraints:
- Produce between 3 and 5 recommendations, ranked roughly by expected impact.
- Each recommendation must target one or more of the supplied gap queries (reference them \
by their query_uuid in target_query_uuids).
- content_type must be exactly one of: "blog_post", "landing_page", "faq", \
"comparison_page", "case_study".
- title must be a specific, publishable content title, not a generic instruction.
- rationale must explain, in 1-3 sentences, why this content closes the specific visibility \
gap (reference the query intent and why the domain is currently missing).
- target_keywords must be 3-8 concrete keywords/topics the content should cover.
- priority must be exactly one of: "high", "medium", "low", based on the opportunity scores \
of the queries it targets.
- You must call the `emit_recommendations` tool exactly once with your full result. Do not \
respond in plain text."""

USER_PROMPT_TEMPLATE = """Target business:
- Name: {name}
- Domain: {domain}
- Industry: {industry}
- Description: {description}

High-opportunity queries where {name} is currently NOT visible (query_uuid | opportunity_score | query_text):
{gap_queries}

Generate the content recommendation set now."""

INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "recommendations": {
            "type": "array",
            "minItems": 3,
            "maxItems": 5,
            "items": {
                "type": "object",
                "properties": {
                    "target_query_uuids": {"type": "array", "items": {"type": "string"}},
                    "content_type": {
                        "type": "string",
                        "enum": [
                            "blog_post",
                            "landing_page",
                            "faq",
                            "comparison_page",
                            "case_study",
                        ],
                    },
                    "title": {"type": "string"},
                    "rationale": {"type": "string"},
                    "target_keywords": {"type": "array", "items": {"type": "string"}},
                    "priority": {"type": "string", "enum": ["high", "medium", "low"]},
                },
                "required": [
                    "target_query_uuids",
                    "content_type",
                    "title",
                    "rationale",
                    "target_keywords",
                    "priority",
                ],
            },
        }
    },
    "required": ["recommendations"],
}


class ContentRecommendationAgent(BaseAgent):
    def recommend(
        self, profile: dict[str, Any], gap_queries: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], int]:
        if not gap_queries:
            return [], 0

        lines = [
            f"- {q['uuid']} | {q['opportunity_score']:.2f} | {q['query_text']}"
            for q in gap_queries
        ]
        user_prompt = USER_PROMPT_TEMPLATE.format(
            name=profile["name"],
            domain=profile["domain"],
            industry=profile["industry"],
            description=profile.get("description") or "n/a",
            gap_queries="\n".join(lines),
        )

        try:
            payload, tokens_used = self.call_llm(
                system_prompt=SYSTEM_PROMPT,
                user_prompt=user_prompt,
                tool_name="emit_recommendations",
                tool_description="Return the generated content recommendation set.",
                input_schema=INPUT_SCHEMA,
                max_tokens=3000,
            )
            valid_uuids = {q["uuid"] for q in gap_queries}
            recs = self._validate(payload, valid_uuids)
            return recs, tokens_used
        except AgentError as exc:
            logger.warning("Recommendation agent falling back to mock output: %s", exc)
            return self._mock(profile, gap_queries), 0

    @staticmethod
    def _validate(payload: dict[str, Any], valid_uuids: set[str]) -> list[dict[str, Any]]:
        raw = payload.get("recommendations")
        if not isinstance(raw, list) or not raw:
            raise AgentError("no_recommendations_in_payload")

        cleaned = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title", "")).strip()
            rationale = str(item.get("rationale", "")).strip()
            if not title or not rationale:
                continue
            content_type = item.get("content_type", "blog_post")
            if content_type not in {
                "blog_post",
                "landing_page",
                "faq",
                "comparison_page",
                "case_study",
            }:
                content_type = "blog_post"
            priority = item.get("priority", "medium")
            if priority not in {"high", "medium", "low"}:
                priority = "medium"
            keywords = [str(k).strip() for k in (item.get("target_keywords") or []) if str(k).strip()]
            target_uuids = [u for u in (item.get("target_query_uuids") or []) if u in valid_uuids]

            cleaned.append(
                {
                    "target_query_uuids": target_uuids,
                    "content_type": content_type,
                    "title": title,
                    "rationale": rationale,
                    "target_keywords": keywords,
                    "priority": priority,
                }
            )

        if not cleaned:
            raise AgentError("all_recommendations_invalid_after_cleaning")
        return cleaned[:5]

    @staticmethod
    def _mock(profile: dict[str, Any], gap_queries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        results = []
        for q in gap_queries[:4]:
            results.append(
                {
                    "target_query_uuids": [q["uuid"]],
                    "content_type": "comparison_page" if "vs" in q["query_text"].lower() else "blog_post",
                    "title": f"[mock] Content addressing: {q['query_text']}",
                    "rationale": (
                        f"[mock] {profile['name']} does not currently appear for this query; "
                        "publishing targeted content would close the visibility gap. "
                        "Configure ANTHROPIC_API_KEY for real recommendations."
                    ),
                    "target_keywords": [profile["industry"], profile["name"], "comparison"],
                    "priority": "high" if q["opportunity_score"] >= 0.7 else "medium",
                }
            )
        return results
