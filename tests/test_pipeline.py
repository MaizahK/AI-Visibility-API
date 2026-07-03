"""Tests for PipelineOrchestrator behavior not already covered via the API tests
(the score_history cap, specifically)."""
from app.extensions import db
from app.models import BusinessProfile, DiscoveredQuery
from app.services.pipeline import MAX_SCORE_HISTORY, PipelineOrchestrator


def test_recheck_caps_score_history_length(app):
    with app.app_context():
        profile = BusinessProfile(
            name="Frase", domain="frase.io", industry="SEO Content Tools", competitors=[]
        )
        query = DiscoveredQuery(
            profile_uuid=None,
            query_text="What is the best SEO tool?",
            intent_type="comparison",
            score_history=[0.1],
        )
        profile.uuid = "test-profile"
        query.profile_uuid = profile.uuid
        db.session.add(profile)
        db.session.add(query)
        db.session.commit()

        orchestrator = PipelineOrchestrator(app.config)
        for _ in range(MAX_SCORE_HISTORY + 5):
            orchestrator.recheck_query(query, profile)

        assert len(query.score_history) == MAX_SCORE_HISTORY
        assert query.score_history[-1] == query.opportunity_score
