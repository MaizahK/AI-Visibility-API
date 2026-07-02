import logging
import os

from flask import Flask, jsonify

from app.api import register_blueprints
from app.api.errors import register_error_handlers
from app.config import config_by_name
from app.extensions import cors, db, limiter, migrate
from app.services.pipeline import PipelineOrchestrator
from app import models  # noqa: F401  (registers models on db.metadata)


def create_app(config_name: str | None = None) -> Flask:
    config_name = config_name or os.environ.get("FLASK_ENV", "development")
    app = Flask(__name__)
    app.config.from_object(config_by_name.get(config_name, config_by_name["development"]))

    logging.basicConfig(level=logging.INFO)

    db.init_app(app)
    migrate.init_app(app, db)
    cors.init_app(app, resources={r"/api/*": {"origins": "*"}})
    limiter.init_app(app)

    register_error_handlers(app)
    register_blueprints(app)

    # Agents/orchestrator are stateless w.r.t. Flask config, so build once per app.
    app.extensions["pipeline_orchestrator"] = PipelineOrchestrator(app.config)

    @app.get("/health")
    def health():
        return jsonify({"status": "ok"}), 200

    return app
