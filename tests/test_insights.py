"""Unit tests for the insights aggregation logic with hand-crafted query rows,
so the top-domains/brand-entities split and share-of-voice math are pinned
down precisely rather than only exercised indirectly through the mock pipeline.
"""
from app.extensions import db
from app.models import BusinessProfile, DiscoveredQuery
from app.services.insights import compute_profile_insights


def _make_profile_with_queries(cited_domains_per_query):
    profile = BusinessProfile(
        uuid="p1",
        name="Frase",
        domain="frase.io",
        industry="SEO Content Tools",
        competitors=["surferseo.com", "clearscope.io"],
    )
    db.session.add(profile)
    for i, cited in enumerate(cited_domains_per_query):
        db.session.add(
            DiscoveredQuery(
                uuid=f"q{i}",
                profile_uuid=profile.uuid,
                query_text=f"query {i}",
                estimated_search_volume=1000,
                domain_visible="frase.io" in cited,
                cited_domains=cited,
            )
        )
    db.session.commit()
    return profile


def test_top_source_domains_excludes_tracked_domains(app):
    with app.app_context():
        profile = _make_profile_with_queries(
            [
                ["frase.io", "g2.com"],
                ["surferseo.com", "g2.com", "reddit.com"],
                ["g2.com"],
            ]
        )
        insights = compute_profile_insights(profile)

        source_domains = {row["domain"] for row in insights["top_source_domains"]}
        assert "frase.io" not in source_domains
        assert "surferseo.com" not in source_domains
        assert source_domains == {"g2.com", "reddit.com"}
        top = insights["top_source_domains"][0]
        assert top["domain"] == "g2.com"
        assert top["count"] == 3


def test_top_brand_entities_only_includes_tracked_domains(app):
    with app.app_context():
        profile = _make_profile_with_queries(
            [
                ["frase.io", "g2.com"],
                ["surferseo.com", "clearscope.io"],
                ["clearscope.io"],
            ]
        )
        insights = compute_profile_insights(profile)

        brand_domains = [row["domain"] for row in insights["top_brand_entities"]]
        assert set(brand_domains) == {"frase.io", "surferseo.com", "clearscope.io"}
        assert insights["top_brand_entities"][0]["domain"] == "clearscope.io"
        assert insights["top_brand_entities"][0]["name"] == "Clearscope"


def test_share_of_voice_percentages_and_you_flag(app):
    with app.app_context():
        profile = _make_profile_with_queries(
            [
                ["frase.io"],
                ["surferseo.com"],
                ["surferseo.com"],
                ["clearscope.io"],
            ]
        )
        insights = compute_profile_insights(profile)

        by_domain = {row["domain"]: row for row in insights["share_of_voice"]}
        assert by_domain["frase.io"]["pct"] == 25
        assert by_domain["frase.io"]["is_you"] is True
        assert by_domain["surferseo.com"]["pct"] == 50
        assert by_domain["surferseo.com"]["is_you"] is False
        assert by_domain["clearscope.io"]["pct"] == 25
        # sorted descending by share
        assert [row["domain"] for row in insights["share_of_voice"]][0] == "surferseo.com"


def test_totals_and_delta_with_no_prior_run(app):
    with app.app_context():
        profile = _make_profile_with_queries([["frase.io"], []])
        db.session.get(DiscoveredQuery, "q0").estimated_search_volume = 500
        db.session.get(DiscoveredQuery, "q1").estimated_search_volume = 300
        db.session.commit()
        insights = compute_profile_insights(profile)

        assert insights["total_queries"] == 2
        assert insights["total_mentions"] == 1
        assert insights["total_search_volume"] == 800
        assert insights["total_visible_volume"] == 500
        assert insights["avg_opportunity_score_delta_pct"] is None
