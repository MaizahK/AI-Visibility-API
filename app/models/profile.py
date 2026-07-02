from app.extensions import db
from app.models.base import TimestampMixin, gen_uuid
from app.models.query import DiscoveredQuery


class BusinessProfile(TimestampMixin, db.Model):
    __tablename__ = "business_profiles"

    uuid = db.Column(db.String(36), primary_key=True, default=gen_uuid)
    name = db.Column(db.String(255), nullable=False)
    domain = db.Column(db.String(255), nullable=False, index=True)
    industry = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, nullable=True)
    competitors = db.Column(db.JSON, nullable=False, default=list)
    status = db.Column(db.String(32), nullable=False, default="created")

    pipeline_runs = db.relationship(
        "PipelineRun", backref="profile", lazy="dynamic", cascade="all, delete-orphan"
    )
    queries = db.relationship(
        "DiscoveredQuery", backref="profile", lazy="dynamic", cascade="all, delete-orphan"
    )
    recommendations = db.relationship(
        "ContentRecommendation", backref="profile", lazy="dynamic", cascade="all, delete-orphan"
    )

    def to_dict(self) -> dict:
        return {
            "profile_uuid": self.uuid,
            "name": self.name,
            "domain": self.domain,
            "industry": self.industry,
            "description": self.description,
            "competitors": self.competitors or [],
            "status": self.status,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }

    def to_dict_with_stats(self) -> dict:
        data = self.to_dict()
        query_count = self.queries.count()
        avg_score = db.session.query(
            db.func.avg(__import__("app.models.query", fromlist=["DiscoveredQuery"]).DiscoveredQuery.opportunity_score)
        ).filter_by(profile_uuid=self.uuid).scalar()
        last_run = self.pipeline_runs.order_by(db.desc("started_at")).first()
        data["stats"] = {
            "total_queries_discovered": query_count,
            "avg_opportunity_score": round(avg_score, 4) if avg_score is not None else None,
            "total_recommendations": self.recommendations.count(),
            "last_run_status": last_run.status if last_run else None,
            "last_run_at": last_run.started_at.isoformat() if last_run else None,
            "total_runs": self.pipeline_runs.count(),
        }
        return data
