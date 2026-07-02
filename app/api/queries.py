from __future__ import annotations

from flask import Blueprint, current_app, jsonify

from app.api.errors import APIError
from app.extensions import db
from app.models import BusinessProfile, DiscoveredQuery
from app.services.pipeline import PipelineOrchestrator

queries_bp = Blueprint("queries", __name__, url_prefix="/api/v1/queries")


@queries_bp.post("/<query_uuid>/recheck")
def recheck_query(query_uuid: str):
    query = db.session.get(DiscoveredQuery, query_uuid)
    if query is None:
        raise APIError(f"Query {query_uuid} not found", status_code=404, code="query_not_found")

    profile = db.session.get(BusinessProfile, query.profile_uuid)
    if profile is None:
        raise APIError("Owning profile no longer exists", status_code=409, code="profile_missing")

    orchestrator: PipelineOrchestrator = current_app.extensions["pipeline_orchestrator"]
    try:
        updated = orchestrator.recheck_query(query, profile)
    except Exception as exc:
        raise APIError(
            f"Recheck failed: {exc}", status_code=502, code="recheck_failed"
        ) from exc

    return jsonify(updated.to_dict()), 200
