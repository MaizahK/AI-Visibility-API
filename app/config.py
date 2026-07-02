import os


class Config:
    """Base configuration loaded from environment variables."""

    SECRET_KEY = os.environ.get("SECRET_KEY", "change-me")
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL", "sqlite:///dev.db")
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY")
    OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY")

    # Which agents run in "mock mode" (deterministic, no network call) when no
    # API key is configured. This keeps the app runnable out of the box for
    # local evaluation/testing without requiring paid credentials.
    AI_MOCK_MODE = os.environ.get("AI_MOCK_MODE", "auto")  # auto | true | false

    DISCOVERY_MODEL = os.environ.get("DISCOVERY_MODEL", "claude-haiku-4-5-20251001")
    SCORING_MODEL = os.environ.get("SCORING_MODEL", "claude-sonnet-5")
    RECOMMENDATION_MODEL = os.environ.get("RECOMMENDATION_MODEL", "claude-sonnet-5")

    DATAFORSEO_LOGIN = os.environ.get("DATAFORSEO_LOGIN")
    DATAFORSEO_PASSWORD = os.environ.get("DATAFORSEO_PASSWORD")

    RATELIMIT_STORAGE_URI = os.environ.get("RATELIMIT_STORAGE_URI", "memory://")

    PIPELINE_MAX_QUERIES = int(os.environ.get("PIPELINE_MAX_QUERIES", "15"))


class DevelopmentConfig(Config):
    DEBUG = True


class TestingConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    AI_MOCK_MODE = "true"
    RATELIMIT_ENABLED = False


class ProductionConfig(Config):
    DEBUG = False


config_by_name = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}
