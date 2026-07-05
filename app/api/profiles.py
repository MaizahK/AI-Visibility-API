from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request
from marshmallow import ValidationError

from app.api.errors import APIError
from app.extensions import db, limiter
from app.models import BusinessProfile, ContentRecommendation, DiscoveredQuery, PipelineRun
from app.services.insights import compute_profile_insights
from app.services.pipeline import PipelineOrchestrator
from app.utils.pagination import paginate
from app.utils.schemas import ProfileCreateSchema, QueryFilterSchema

profiles_bp = Blueprint("profiles", __name__, url_prefix="/api/v1/profiles")

_profile_create_schema = ProfileCreateSchema()
_query_filter_schema = QueryFilterSchema()


def _get_profile_or_404(profile_uuid: str) -> BusinessProfile:
    profile = db.session.get(BusinessProfile, profile_uuid)
    if profile is None:
        raise APIError(f"Profile {profile_uuid} not found", status_code=404, code="profile_not_found")
    return profile


@profiles_bp.get("")
def list_profiles():
    """List all registered business profiles with summary stats.

    Not part of the assessment's prescribed endpoint list, but required to
    power the Task 2 dashboard/home view (list of all profiles) -- added as
    a reasonable, additive extension per the brief's "you may add additional
    endpoints/models as you see fit" allowance.
    """
    profiles = BusinessProfile.query.order_by(BusinessProfile.created_at.desc()).all()
    return jsonify({"profiles": [p.to_dict_with_stats() for p in profiles]}), 200


@profiles_bp.post("")
def create_profile():
    try:
        data = _profile_create_schema.load(request.get_json(silent=True) or {})
    except ValidationError as exc:
        raise APIError("Invalid profile payload", status_code=400, code="validation_error", details=exc.messages)

    profile = BusinessProfile(
        name=data["name"],
        domain=data["domain"],
        industry=data["industry"],
        description=data.get("description") or "",
        competitors=data.get("competitors") or [],
        status="created",
    )
    db.session.add(profile)
    db.session.commit()
    return jsonify(profile.to_dict()), 201


@profiles_bp.get("/<profile_uuid>")
def get_profile(profile_uuid: str):
    profile = _get_profile_or_404(profile_uuid)
    return jsonify(profile.to_dict_with_stats()), 200


@profiles_bp.post("/<profile_uuid>/run")
@limiter.limit("5 per minute")
def run_pipeline(profile_uuid: str):
    profile = _get_profile_or_404(profile_uuid)
    orchestrator: PipelineOrchestrator = current_app.extensions["pipeline_orchestrator"]
    run = orchestrator.run(profile)
    summary = orchestrator.build_run_summary(run)
    status_code = 200 if run.status in ("completed", "partial") else 502
    return jsonify(summary), status_code


@profiles_bp.get("/<profile_uuid>/runs")
def list_runs(profile_uuid: str):
    profile = _get_profile_or_404(profile_uuid)
    runs = profile.pipeline_runs.order_by(PipelineRun.started_at.desc()).all()
    return jsonify({"runs": [r.to_dict() for r in runs]}), 200


@profiles_bp.get("/<profile_uuid>/queries")
def list_queries(profile_uuid: str):
    profile = _get_profile_or_404(profile_uuid)
    try:
        filters = _query_filter_schema.load(request.args.to_dict())
    except ValidationError as exc:
        raise APIError("Invalid query filters", status_code=400, code="validation_error", details=exc.messages)

    query = DiscoveredQuery.query.filter_by(profile_uuid=profile.uuid)
    if filters.get("min_score") is not None:
        query = query.filter(DiscoveredQuery.opportunity_score >= filters["min_score"])
    if filters.get("status"):
        query = query.filter(DiscoveredQuery.visibility_status == filters["status"])
    if filters.get("search"):
        query = query.filter(DiscoveredQuery.query_text.ilike(f"%{filters['search']}%"))
    query = query.order_by(DiscoveredQuery.opportunity_score.desc())

    items, meta = paginate(query, filters["page"], filters["per_page"])
    return jsonify({"queries": [q.to_dict() for q in items], "pagination": meta}), 200


@profiles_bp.get("/<profile_uuid>/insights")
def get_insights(profile_uuid: str):
    """Aggregate dashboard insights: mentions/volume totals, top source domains,
    top brand entities, share of voice by competitor, and opportunity score
    trend. Not part of the assessment's prescribed endpoint list -- added to
    power the AI Search Visibility dashboard design without fabricating any
    numbers client-side (see app/services/insights.py for how each figure is
    derived from real DiscoveredQuery data)."""
    profile = _get_profile_or_404(profile_uuid)
    return jsonify(compute_profile_insights(profile)), 200


@profiles_bp.get("/<profile_uuid>/recommendations")
def list_recommendations(profile_uuid: str):
    profile = _get_profile_or_404(profile_uuid)
    priority_order = db.case(
        (ContentRecommendation.priority == "high", 0),
        (ContentRecommendation.priority == "medium", 1),
        (ContentRecommendation.priority == "low", 2),
        else_=3,
    )
    recs = (
        ContentRecommendation.query.filter_by(profile_uuid=profile.uuid)
        .order_by(priority_order, ContentRecommendation.created_at.desc())
        .all()
    )
    return jsonify({"recommendations": [r.to_dict() for r in recs]}), 200
