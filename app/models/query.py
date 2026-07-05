from app.extensions import db
from app.models.base import gen_uuid, utcnow


class DiscoveredQuery(db.Model):
    __tablename__ = "discovered_queries"

    uuid = db.Column(db.String(36), primary_key=True, default=gen_uuid)
    profile_uuid = db.Column(
        db.String(36), db.ForeignKey("business_profiles.uuid"), nullable=False, index=True
    )
    run_uuid = db.Column(
        db.String(36), db.ForeignKey("pipeline_runs.uuid"), nullable=True, index=True
    )

    query_text = db.Column(db.Text, nullable=False)
    intent_type = db.Column(db.String(32), nullable=False, default="informational")
    # informational | comparison | transactional | navigational

    estimated_search_volume = db.Column(db.Integer, nullable=False, default=0)
    competitive_difficulty = db.Column(db.Integer, nullable=False, default=50)  # 0-100
    opportunity_score = db.Column(db.Float, nullable=False, default=0.0, index=True)  # 0-1
    # Chronological opportunity_score snapshots (oldest first), one entry added per
    # discovery/recheck scoring pass. Powers the sparkline on the frontend query table.
    # Capped at MAX_SCORE_HISTORY entries (see below) so it can't grow unbounded.
    score_history = db.Column(db.JSON, nullable=False, default=list)

    domain_visible = db.Column(db.Boolean, nullable=False, default=False)
    visibility_position = db.Column(db.Integer, nullable=True)
    visibility_status = db.Column(db.String(16), nullable=False, default="unknown")
    # visible | not_visible | unknown
    visibility_reasoning = db.Column(db.Text, nullable=True)
    # Domains (target + competitors + generic reference sites) the scoring agent
    # simulated as likely cited in the AI-generated answer, most-prominent first.
    # Powers "Top Source Domains" / "Share of Voice by Competitor" aggregates.
    cited_domains = db.Column(db.JSON, nullable=False, default=list)

    discovered_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    recommendations = db.relationship(
        "ContentRecommendation", backref="source_query", lazy="dynamic", cascade="all, delete-orphan"
    )

    def to_dict(self) -> dict:
        return {
            "query_uuid": self.uuid,
            "profile_uuid": self.profile_uuid,
            "run_uuid": self.run_uuid,
            "query_text": self.query_text,
            "intent_type": self.intent_type,
            "estimated_search_volume": self.estimated_search_volume,
            "competitive_difficulty": self.competitive_difficulty,
            "opportunity_score": round(self.opportunity_score, 4),
            "score_history": [round(s, 4) for s in (self.score_history or [])],
            "domain_visible": self.domain_visible,
            "visibility_position": self.visibility_position,
            "visibility_status": self.visibility_status,
            "visibility_reasoning": self.visibility_reasoning,
            "cited_domains": self.cited_domains or [],
            "share_of_voice": self.share_of_voice,
            "discovered_at": self.discovered_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }

    @property
    def share_of_voice(self) -> int:
        """This query's share of voice (0-100): 100 / number of cited domains if the
        target is visible (an equal-weight split among whoever got cited), else 0."""
        cited_count = len(self.cited_domains or [])
        if not self.domain_visible or cited_count == 0:
            return 0
        return round(100 / cited_count)
