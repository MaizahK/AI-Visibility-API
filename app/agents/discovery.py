"""Agent 1 -- Query Discovery Agent.

Given a business profile, generates 10-20 realistic, commercially relevant
natural-language questions that buyers in this space would ask an AI
assistant (ChatGPT, Claude, Perplexity, etc.).
"""
from __future__ import annotations

import logging
from typing import Any

from app.agents.base import AgentError, BaseAgent

logger = logging.getLogger("app.agents.discovery")

SYSTEM_PROMPT = """You are the Query Discovery Agent inside an AI-visibility intelligence \
platform. Your sole job is to imagine the exact natural-language questions real buyers \
type into AI assistants (ChatGPT, Claude, Perplexity) when they are researching products \
or services in a given competitive space.

Constraints:
- Produce between 10 and 20 questions. Never fewer than 10, never more than 20.
- Every question must be something a prospective customer would plausibly type verbatim. \
Do not write SEO keywords or fragments -- full natural-language questions only.
- Bias toward commercially relevant intent: "best X for Y", "X vs Y", "is X worth it", \
"how do I choose between X and Y", pricing/comparison/alternative questions. Mix in a \
smaller number of informational "how does X work" questions for coverage.
- Reference the target's industry and, where natural, its named competitors by name \
(e.g. "X vs Y", "alternatives to Y").
- Classify each question's intent_type as exactly one of: "comparison", "transactional", \
"informational", "navigational".
- Do not repeat near-duplicate questions.
- You must call the `emit_queries` tool exactly once with your full result. Do not respond \
in plain text."""

USER_PROMPT_TEMPLATE = """Business profile:
- Name: {name}
- Domain: {domain}
- Industry: {industry}
- Description: {description}
- Known competitors: {competitors}

Generate the discovery query set for this business now."""

INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "queries": {
            "type": "array",
            "minItems": 10,
            "maxItems": 20,
            "items": {
                "type": "object",
                "properties": {
                    "query_text": {"type": "string"},
                    "intent_type": {
                        "type": "string",
                        "enum": ["comparison", "transactional", "informational", "navigational"],
                    },
                },
                "required": ["query_text", "intent_type"],
            },
        }
    },
    "required": ["queries"],
}

_MOCK_TEMPLATES = [
    ("What is the best {industry} tool in {year}?", "comparison"),
    ("{name} vs {competitor} -- which is better?", "comparison"),
    ("Top alternatives to {competitor} for {industry}", "comparison"),
    ("Is {name} worth it for {industry} teams?", "transactional"),
    ("How much does {name} cost compared to {competitor}?", "transactional"),
    ("How do I choose a {industry} platform?", "informational"),
    ("What does {name} do and who is it for?", "navigational"),
    ("Best {industry} software for small businesses", "comparison"),
    ("{competitor} review: pros and cons", "informational"),
    ("How does {name} compare to {competitor} on pricing?", "comparison"),
    ("What are the top-rated {industry} tools this year?", "comparison"),
    ("Is there a free alternative to {competitor}?", "transactional"),
    ("What features should I look for in a {industry} tool?", "informational"),
    ("How do enterprises use {name} for {industry}?", "informational"),
    ("{name} pricing plans explained", "navigational"),
]


class QueryDiscoveryAgent(BaseAgent):
    def discover(self, profile: dict[str, Any]) -> tuple[list[dict[str, str]], int]:
        competitors = profile.get("competitors") or []
        user_prompt = USER_PROMPT_TEMPLATE.format(
            name=profile["name"],
            domain=profile["domain"],
            industry=profile["industry"],
            description=profile.get("description") or "n/a",
            competitors=", ".join(competitors) if competitors else "none listed",
        )

        try:
            payload, tokens_used = self.call_llm(
                system_prompt=SYSTEM_PROMPT,
                user_prompt=user_prompt,
                tool_name="emit_queries",
                tool_description="Return the discovered set of buyer questions.",
                input_schema=INPUT_SCHEMA,
            )
            queries = self._validate(payload)
            return queries, tokens_used
        except AgentError as exc:
            logger.warning("Discovery agent falling back to mock output: %s", exc)
            return self._mock(profile), 0

    @staticmethod
    def _validate(payload: dict[str, Any]) -> list[dict[str, str]]:
        raw = payload.get("queries")
        if not isinstance(raw, list) or not raw:
            raise AgentError("no_queries_in_payload")

        cleaned: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in raw:
            if not isinstance(item, dict):
                continue
            text = str(item.get("query_text", "")).strip()
            intent = str(item.get("intent_type", "informational")).strip().lower()
            if intent not in {"comparison", "transactional", "informational", "navigational"}:
                intent = "informational"
            if not text or text.lower() in seen:
                continue
            seen.add(text.lower())
            cleaned.append({"query_text": text, "intent_type": intent})

        if not cleaned:
            raise AgentError("all_queries_invalid_after_cleaning")
        return cleaned[:20]

    @staticmethod
    def _mock(profile: dict[str, Any]) -> list[dict[str, str]]:
        import datetime

        competitors = profile.get("competitors") or ["a leading competitor"]
        year = datetime.datetime.now().year
        results = []
        for i, (template, intent) in enumerate(_MOCK_TEMPLATES):
            competitor = competitors[i % len(competitors)]
            text = template.format(
                name=profile["name"],
                industry=profile["industry"],
                competitor=competitor,
                year=year,
            )
            results.append({"query_text": text, "intent_type": intent})
        return results
