"""Consistent error response format across every endpoint.

Every error response has the shape:
    {"error": {"code": "<snake_case_code>", "message": "<human readable>", "details": {...}}}
"""
from __future__ import annotations

import logging

from flask import jsonify
from marshmallow import ValidationError
from werkzeug.exceptions import HTTPException

logger = logging.getLogger("app.api.errors")


class APIError(Exception):
    def __init__(self, message: str, status_code: int = 400, code: str = "bad_request", details=None):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.details = details or {}


def _error_body(code: str, message: str, details=None):
    return {"error": {"code": code, "message": message, "details": details or {}}}


def register_error_handlers(app):
    @app.errorhandler(APIError)
    def handle_api_error(err: APIError):
        return jsonify(_error_body(err.code, err.message, err.details)), err.status_code

    @app.errorhandler(ValidationError)
    def handle_validation_error(err: ValidationError):
        return jsonify(_error_body("validation_error", "Request validation failed", err.messages)), 400

    @app.errorhandler(HTTPException)
    def handle_http_exception(err: HTTPException):
        code = (err.name or "http_error").lower().replace(" ", "_")
        return jsonify(_error_body(code, err.description or err.name)), err.code or 500

    @app.errorhandler(Exception)
    def handle_unexpected_error(err: Exception):
        logger.exception("Unhandled exception")
        return jsonify(_error_body("internal_server_error", "An unexpected error occurred")), 500
