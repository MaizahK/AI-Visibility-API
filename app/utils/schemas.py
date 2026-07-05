from marshmallow import Schema, fields, validate


class ProfileCreateSchema(Schema):
    name = fields.String(required=True, validate=validate.Length(min=1, max=255))
    domain = fields.String(required=True, validate=validate.Length(min=1, max=255))
    industry = fields.String(required=True, validate=validate.Length(min=1, max=255))
    description = fields.String(load_default="", allow_none=True)
    competitors = fields.List(fields.String(), load_default=list)


class QueryFilterSchema(Schema):
    min_score = fields.Float(load_default=None, validate=validate.Range(min=0.0, max=1.0))
    status = fields.String(
        load_default=None, validate=validate.OneOf(["visible", "not_visible", "unknown"])
    )
    search = fields.String(load_default=None, validate=validate.Length(max=255))
    page = fields.Integer(load_default=1, validate=validate.Range(min=1))
    per_page = fields.Integer(load_default=20, validate=validate.Range(min=1, max=100))
