"""Agent 2 -- Visibility Scoring Agent.

Given a single discovered query and the target business profile, simulates
which domains would likely be cited/mentioned in an AI-generated answer for
that query -- the target's own domain, its named competitors, and any
well-known generic reference sites (G2, Capterra, Reddit, Wikipedia, review
blogs, etc.) relevant to the industry. Real search-volume and
competitive-difficulty numbers are sourced separately from
``app.services.search_data`` (real data API when configured) -- this agent is
only responsible for the citation/visibility judgement, which is inherently a
simulation since we cannot query every AI assistant live for every question.

``domain_visible`` and ``visibility_position`` are *derived* from whether/where
the target's own domain appears in ``cited_domains``, rather than asked for
directly -- this keeps a single source of truth and lets the same
``cited_domains`` list power cross-profile aggregates (top source domains,
share of voice by competitor) that a bare boolean could never support.
"""
from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

from app.agents.base import AgentError, BaseAgent

logger = logging.getLogger("app.agents.scoring")

SYSTEM_PROMPT = """You are the Visibility Scoring Agent inside an AI-visibility intelligence \
platform. Given one buyer question and a target business (with its competitors), you \
simulate, using your knowledge of how AI assistants typically construct answers to this \
kind of question, which domains would likely be cited or mentioned in the answer.

Reasoning guidance:
- List up to 6 domains, ordered by how prominently you'd expect each to be cited (most \
prominent first). Bare domains only (e.g. "example.com"), no URLs or protocols.
- Draw from three sources: (1) the target's own domain, (2) its named competitors, and \
(3) well-known generic reference sites genuinely relevant to this industry and question \
(e.g. G2, Capterra, TrustRadius, Reddit, Wikipedia, YouTube, ProductHunt, or a relevant \
trade publication) -- only include ones you'd credibly expect an AI assistant to cite for \
this specific question, not a generic filler list.
- If the question names a competitor directly and not the target, the target is less likely \
to be cited unless it is a well-known category leader.
- Comparison and "best of" questions tend to cite 3-6 sources; niche or newer brands are \
less likely to make that list. Informational questions cite brands less often (they focus \
on concepts) -- it is normal and expected for cited_domains to be short or empty for these.
- Do not pad the list to hit a target length -- an empty or short list is a valid, honest \
answer when nothing would plausibly be cited.

You must call the `emit_visibility` tool exactly once with your result. Do not respond in \
plain text."""

USER_PROMPT_TEMPLATE = """Target business:
- Name: {name}
- Domain: {domain}
- Industry: {industry}
- Competitors: {competitors}

Buyer question to evaluate: "{query_text}"
Question intent type: {intent_type}

Simulate which domains an AI assistant would likely cite when answering this question, and \
explain your reasoning in 1-2 sentences."""

INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "cited_domains": {
            "type": "array",
            "maxItems": 6,
            "items": {"type": "string"},
            "description": "Bare domains, ordered most-prominent first. May be empty.",
        },
        "reasoning": {"type": "string"},
    },
    "required": ["cited_domains", "reasoning"],
}

_DOMAIN_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")


def _normalize_domain(raw: str) -> str | None:
    cleaned = raw.strip().lower()
    cleaned = re.sub(r"^https?://", "", cleaned)
    cleaned = re.sub(r"^www\.", "", cleaned)
    cleaned = cleaned.split("/")[0]
    return cleaned if _DOMAIN_RE.match(cleaned) else None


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
                tool_description="Return the simulated citation judgement for this query.",
                input_schema=INPUT_SCHEMA,
            )
            result = self._validate(payload, profile["domain"])
            return result, tokens_used
        except AgentError as exc:
            logger.warning("Scoring agent falling back to mock output for %r: %s", query_text, exc)
            return self._mock(profile, query_text), 0

    @staticmethod
    def _validate(payload: dict[str, Any], target_domain: str) -> dict[str, Any]:
        raw_domains = payload.get("cited_domains")
        if not isinstance(raw_domains, list):
            raise AgentError("missing_cited_domains")

        cited: list[str] = []
        seen: set[str] = set()
        for item in raw_domains:
            normalized = _normalize_domain(str(item))
            if normalized and normalized not in seen:
                seen.add(normalized)
                cited.append(normalized)
        cited = cited[:6]

        reasoning = str(payload.get("reasoning", "")).strip() or "No reasoning provided."
        return VisibilityScoringAgent._derive_visibility(cited, target_domain, reasoning)

    @staticmethod
    def _derive_visibility(cited: list[str], target_domain: str, reasoning: str) -> dict[str, Any]:
        target_normalized = _normalize_domain(target_domain) or target_domain.strip().lower()
        position = None
        for idx, domain in enumerate(cited):
            if domain == target_normalized:
                position = idx + 1
                break
        return {
            "domain_visible": position is not None,
            "visibility_position": position,
            "cited_domains": cited,
            "reasoning": reasoning,
        }

    @staticmethod
    def _mock(profile: dict[str, Any], query_text: str) -> dict[str, Any]:
        """Deterministic pseudo-simulation so the pipeline is runnable without an API key."""
        digest = hashlib.sha256(f"{profile['domain']}::{query_text}".encode()).hexdigest()
        score = int(digest[:8], 16) / 0xFFFFFFFF
        name_mentioned = profile["name"].lower() in query_text.lower()

        generic_sites = ["g2.com", "capterra.com", "reddit.com", "wikipedia.org", "producthunt.com"]
        competitors = [c for c in (profile.get("competitors") or []) if _normalize_domain(c)]

        cited: list[str] = []
        if name_mentioned or score > 0.35:
            cited.append(profile["domain"])
        for i, comp in enumerate(competitors):
            if int(digest[(i * 2) % 32 : (i * 2) % 32 + 2] or "00", 16) / 255 > 0.3:
                cited.append(comp)
        generic_idx = int(digest[16:18], 16) % len(generic_sites)
        cited.append(generic_sites[generic_idx])
        cited = cited[:6]

        return VisibilityScoringAgent._derive_visibility(
            cited,
            profile["domain"],
            "[mock] Deterministic placeholder judgement generated without an LLM call; "
            "configure ANTHROPIC_API_KEY for real simulated reasoning.",
        )
