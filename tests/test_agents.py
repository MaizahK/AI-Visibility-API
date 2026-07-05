"""Agent unit tests using a fake Anthropic client -- no network calls, no API key."""
from __future__ import annotations

from types import SimpleNamespace

from app.agents.discovery import QueryDiscoveryAgent
from app.agents.recommendation import ContentRecommendationAgent
from app.agents.scoring import VisibilityScoringAgent

PROFILE = {
    "name": "Frase",
    "domain": "frase.io",
    "industry": "SEO Content Tools",
    "description": "AI content briefs",
    "competitors": ["surferseo.com", "clearscope.io"],
}


class FakeMessages:
    def __init__(self, response_factory):
        self._response_factory = response_factory
        self.last_kwargs = None

    def create(self, **kwargs):
        self.last_kwargs = kwargs
        return self._response_factory(kwargs)


class FakeClient:
    def __init__(self, response_factory):
        self.messages = FakeMessages(response_factory)


def _tool_use_response(tool_name: str, payload: dict, input_tokens=100, output_tokens=50):
    block = SimpleNamespace(type="tool_use", name=tool_name, input=payload)
    usage = SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens)
    return SimpleNamespace(content=[block], usage=usage)


def _text_only_response(text="not json"):
    block = SimpleNamespace(type="text", text=text)
    usage = SimpleNamespace(input_tokens=10, output_tokens=5)
    return SimpleNamespace(content=[block], usage=usage)


def _make_agent(agent_cls, response_factory):
    agent = agent_cls(model="test-model", api_key="sk-test", mock_mode="false")
    agent._client = FakeClient(response_factory)
    return agent


def test_discovery_agent_parses_valid_tool_response():
    payload = {
        "queries": [
            {"query_text": "What is the best SEO tool?", "intent_type": "comparison"},
            {"query_text": "Frase vs Surfer SEO", "intent_type": "comparison"},
        ]
        * 6  # 12 entries, satisfies the 10-20 range after validation dedupes exact repeats
    }
    # Make them unique so none get deduped away.
    payload["queries"] = [
        {"query_text": f"Question {i}?", "intent_type": "informational"} for i in range(12)
    ]

    agent = _make_agent(QueryDiscoveryAgent, lambda kwargs: _tool_use_response("emit_queries", payload))
    queries, tokens = agent.discover(PROFILE)

    assert len(queries) == 12
    assert tokens == 150
    assert all("query_text" in q and "intent_type" in q for q in queries)


def test_discovery_agent_falls_back_to_mock_on_malformed_response():
    agent = _make_agent(QueryDiscoveryAgent, lambda kwargs: _text_only_response())
    queries, tokens = agent.discover(PROFILE)

    assert tokens == 0
    assert len(queries) >= 10
    assert all("query_text" in q for q in queries)


def test_scoring_agent_parses_valid_tool_response():
    payload = {
        "cited_domains": ["surferseo.com", "frase.io", "g2.com"],
        "reasoning": "Cited as an alternative.",
    }
    agent = _make_agent(
        VisibilityScoringAgent, lambda kwargs: _tool_use_response("emit_visibility", payload)
    )
    result, tokens = agent.score_visibility(PROFILE, "Frase vs Surfer SEO", "comparison")

    assert result == {
        "domain_visible": True,
        "visibility_position": 2,
        "cited_domains": ["surferseo.com", "frase.io", "g2.com"],
        "reasoning": "Cited as an alternative.",
    }
    assert tokens == 150


def test_scoring_agent_derives_not_visible_when_target_domain_absent():
    payload = {"cited_domains": ["surferseo.com", "g2.com"], "reasoning": "Only competitors cited."}
    agent = _make_agent(
        VisibilityScoringAgent, lambda kwargs: _tool_use_response("emit_visibility", payload)
    )
    result, _tokens = agent.score_visibility(PROFILE, "Frase vs Surfer SEO", "comparison")

    assert result["domain_visible"] is False
    assert result["visibility_position"] is None
    assert result["cited_domains"] == ["surferseo.com", "g2.com"]


def test_scoring_agent_falls_back_to_mock_on_missing_tool_use():
    agent = _make_agent(VisibilityScoringAgent, lambda kwargs: _text_only_response())
    result, tokens = agent.score_visibility(PROFILE, "Frase vs Surfer SEO", "comparison")

    assert tokens == 0
    assert "domain_visible" in result
    assert "cited_domains" in result
    assert "[mock]" in result["reasoning"]


def test_recommendation_agent_parses_valid_tool_response():
    gap_queries = [
        {"uuid": "q1", "opportunity_score": 0.9, "query_text": "Best SEO tool?"},
        {"uuid": "q2", "opportunity_score": 0.8, "query_text": "Frase vs Surfer SEO"},
    ]
    payload = {
        "recommendations": [
            {
                "target_query_uuids": ["q1"],
                "content_type": "blog_post",
                "title": "The Best SEO Content Tools in 2026",
                "rationale": "Closes the visibility gap for a high-volume comparison query.",
                "target_keywords": ["seo tool", "content brief"],
                "priority": "high",
            },
            {
                "target_query_uuids": ["q2", "unknown-uuid"],
                "content_type": "comparison_page",
                "title": "Frase vs Surfer SEO: Full Comparison",
                "rationale": "Directly targets a named comparison query.",
                "target_keywords": ["frase vs surfer", "content optimization", "seo"],
                "priority": "medium",
            },
            {
                "target_query_uuids": ["q1"],
                "content_type": "faq",
                "title": "Frase FAQ",
                "rationale": "Answers common buyer questions.",
                "target_keywords": ["frase faq"],
                "priority": "low",
            },
        ]
    }
    agent = _make_agent(
        ContentRecommendationAgent, lambda kwargs: _tool_use_response("emit_recommendations", payload)
    )
    recs, tokens = agent.recommend(PROFILE, gap_queries)

    assert tokens == 150
    assert len(recs) == 3
    # unknown-uuid must be filtered out since it wasn't in the supplied gap query set
    assert recs[1]["target_query_uuids"] == ["q2"]


def test_recommendation_agent_falls_back_to_mock_on_malformed_response():
    gap_queries = [{"uuid": "q1", "opportunity_score": 0.9, "query_text": "Best SEO tool?"}]
    agent = _make_agent(ContentRecommendationAgent, lambda kwargs: _text_only_response())
    recs, tokens = agent.recommend(PROFILE, gap_queries)

    assert tokens == 0
    assert len(recs) >= 1
    assert "[mock]" in recs[0]["title"]


def test_recommendation_agent_returns_empty_without_gap_queries():
    agent = _make_agent(
        ContentRecommendationAgent, lambda kwargs: _tool_use_response("emit_recommendations", {})
    )
    recs, tokens = agent.recommend(PROFILE, [])
    assert recs == []
    assert tokens == 0
