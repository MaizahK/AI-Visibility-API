"""Shared base class for all pipeline agents.

Design notes (see README for full rationale):

- Every agent talks to the LLM through a single "forced tool call" -- we hand
  the model exactly one tool whose ``input_schema`` is the JSON shape we want
  back, and force ``tool_choice`` to that tool. This is far more reliable than
  asking the model to "return JSON" in prose, because the provider validates
  the arguments against the schema before we ever see them.
- ``call_llm`` still wraps every request in a try/except. Network errors,
  missing API keys, and schema/parsing failures all raise ``AgentError``.
  Callers (the orchestrator) decide whether that is fatal for the whole
  pipeline or just for a single item.
- When no API key is configured (or ``AI_MOCK_MODE=true``), agents fall back
  to a deterministic, seeded mock generator so the API is runnable end to end
  without paid credentials. This is clearly logged and surfaced in responses.
"""
from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger("app.agents")


class AgentError(Exception):
    """Raised when an agent cannot produce a usable structured result."""


class BaseAgent:
    def __init__(self, model: str, api_key: str | None, mock_mode: str = "auto"):
        self.model = model
        self.api_key = api_key
        self._client = None

        if mock_mode == "true":
            self.mock_mode = True
        elif mock_mode == "false":
            self.mock_mode = False
        else:  # auto
            self.mock_mode = not bool(api_key)

        if not self.mock_mode:
            try:
                import anthropic

                self._client = anthropic.Anthropic(api_key=api_key)
            except Exception as exc:  # pragma: no cover - import/setup failure
                logger.warning("Falling back to mock mode, could not init Anthropic client: %s", exc)
                self.mock_mode = True

    def call_llm(
        self,
        system_prompt: str,
        user_prompt: str,
        tool_name: str,
        tool_description: str,
        input_schema: dict[str, Any],
        max_tokens: int = 2048,
    ) -> tuple[dict[str, Any], int]:
        """Force a single tool call and return (parsed_json, tokens_used).

        Raises AgentError on any failure so callers can decide how to degrade.
        """
        if self.mock_mode:
            raise AgentError("mock_mode_active")

        try:
            response = self._client.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=system_prompt,
                messages=[{"role": "user", "content": user_prompt}],
                tools=[
                    {
                        "name": tool_name,
                        "description": tool_description,
                        "input_schema": input_schema,
                    }
                ],
                tool_choice={"type": "tool", "name": tool_name},
            )
        except Exception as exc:
            raise AgentError(f"llm_request_failed: {exc}") from exc

        tokens_used = 0
        if getattr(response, "usage", None):
            tokens_used = (response.usage.input_tokens or 0) + (response.usage.output_tokens or 0)

        for block in response.content:
            if getattr(block, "type", None) == "tool_use" and block.name == tool_name:
                payload = block.input
                if isinstance(payload, str):
                    try:
                        payload = json.loads(payload)
                    except json.JSONDecodeError as exc:
                        raise AgentError(f"malformed_json_from_llm: {exc}") from exc
                if not isinstance(payload, dict):
                    raise AgentError("tool_input_not_object")
                return payload, tokens_used

        raise AgentError("no_tool_use_block_in_response")
