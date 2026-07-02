"""Agent 2 -- Visibility Scoring Agent.

Given a single discovered query and the target business profile, simulates
whether the target domain would surface in an AI-generated answer for that
query, and at what position among competitors. Real search-volume and
competitive-difficulty numbers are sourced separately from
``app.services.search_data`` (real data API when configured) -- this agent is
only responsible for the visibility judgement, which is inherently a
simulation since we cannot query every AI assistant live for every question.
"""
from __future__ import annotations

import hashlib
import logging
from typing import Any

from app.agents.base import AgentError, BaseAgent

logger = logging.getLogger("app.agents.scoring")

SYSTEM_PROMPT = """You are the Visibility Scoring Agent inside an AI-visibility intelligence \
platform. Given one buyer question and a target business (with its competitors), you \
simulate, using your knowledge of how AI assistants typically construct answers to this \
kind of question, whether the target domain would likely be mentioned/cited in the answer.

Reasoning guidance:
- If the question names a competitor directly and not the target, the target is less likely \
to be surfaced unless it is a well-known category leader.
- Comparison and "best of" questions tend to surface 3-5 named brands; niche or newer \
brands are less likely to make that list.
- Informational questions surface brands less often (they focus on concepts), so treat \
those as lower visibility likelihood by default.
- visibility_position is the approximate rank (1 = first mentioned) among brands you'd \
expect an AI assistant to cite, or null if you don't expect the target to be mentioned at all.

You must call the `emit_visibility` tool exactly once with your result. Do not respond in \
plain text."""

USER_PROMPT_TEMPLATE = """Target business:
- Name: {name}
- Domain: {domain}
- Industry: {industry}
- Competitors: {competitors}

Buyer question to evaluate: "{query_text}"
Question intent type: {intent_type}

Simulate whether {name} ({domain}) would be visible in an AI assistant's answer to this \
question, and explain your reasoning in 1-2 sentences."""

INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "domain_visible": {"type": "boolean"},
        "visibility_position": {
            "type": ["integer", "null"],
            "description": "1-based rank among cited brands, or null if not visible",
        },
        "reasoning": {"type": "string"},
    },
    "required": ["domain_visible", "reasoning"],
}


class VisibilityScoringAgent(BaseAgent):
    def score_visibility(
        self, profile: dict[str, Any], query_text: str, intent_type: str
    ) -> tuple[dict[str, Any], int]:
        competitors = profile.get("competitors") or []
        user_prompt = USER_PROMPT_TEMPLATE.format(
            name=profile["name"],
            domain=profile["domain"],
            industry=profile["industry"],
            competitors=", ".join(competitors) if competitors else "none listed",
            query_text=query_text,
            intent_type=intent_type,
        )

        try:
            payload, tokens_used = self.call_llm(
                system_prompt=SYSTEM_PROMPT,
                user_prompt=user_prompt,
                tool_name="emit_visibility",
                tool_description="Return the simulated visibility judgement for this query.",
                input_schema=INPUT_SCHEMA,
            )
            result = self._validate(payload)
            return result, tokens_used
        except AgentError as exc:
            logger.warning("Scoring agent falling back to mock output for %r: %s", query_text, exc)
            return self._mock(profile, query_text), 0

    @staticmethod
    def _validate(payload: dict[str, Any]) -> dict[str, Any]:
        if "domain_visible" not in payload:
            raise AgentError("missing_domain_visible")
        visible = bool(payload["domain_visible"])
        position = payload.get("visibility_position")
        if not visible:
            position = None
        elif position is not None:
            try:
                position = max(1, int(position))
            except (TypeError, ValueError):
                position = None
        reasoning = str(payload.get("reasoning", "")).strip() or "No reasoning provided."
        return {
            "domain_visible": visible,
            "visibility_position": position,
            "reasoning": reasoning,
        }

    @staticmethod
    def _mock(profile: dict[str, Any], query_text: str) -> dict[str, Any]:
        """Deterministic pseudo-simulation so the pipeline is runnable without an API key."""
        digest = hashlib.sha256(f"{profile['domain']}::{query_text}".encode()).hexdigest()
        score = int(digest[:8], 16) / 0xFFFFFFFF
        name_mentioned = profile["name"].lower() in query_text.lower()
        visible = name_mentioned or score > 0.6
        position = None
        if visible:
            position = 1 if name_mentioned else 1 + int(score * 4)
        return {
            "domain_visible": visible,
            "visibility_position": position,
            "reasoning": (
                "[mock] Deterministic placeholder judgement generated without an LLM call; "
                "configure ANTHROPIC_API_KEY for real simulated reasoning."
            ),
        }
