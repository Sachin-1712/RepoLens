"""
Application configuration using Pydantic Settings.
All values are loaded from environment variables (or .env file).
"""

from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    """Central configuration sourced from environment variables."""

    # ── App ──────────────────────────────────────────────
    APP_NAME: str = "RepoLens"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = False

    # ── Database ─────────────────────────────────────────
    DATABASE_URL: str = "postgresql+asyncpg://codequery:codequery@db:5432/codequery"
    DATABASE_URL_SYNC: str = "postgresql://codequery:codequery@db:5432/codequery"

    # ── Redis / Celery ───────────────────────────────────
    REDIS_URL: str = "redis://redis:6379/0"

    # ── AI / Embeddings ──────────────────────────────────
    # Switch to Vertex AI in production or Gemini API Key in dev.
    GEMINI_API_KEY: str = ""
    USE_VERTEX_AI: bool = False
    GCP_PROJECT: str = ""
    GCP_LOCATION: str = "us-central1"
    EMBEDDING_MODEL: str = "sentence-transformers/all-MiniLM-L6-v2"  # fastembed supported model
    EMBEDDING_DIMENSION: int = 384  # dimension for all-MiniLM-L6-v2
    LLM_MODEL: str = "gemini-2.5-flash"  # Gemini model name
    GEMINI_MODEL: str = "gemini-2.5-flash"  # Agent Gemini model name
    ENV: str = "development"  # development | production

    # ── Git clone directory ──────────────────────────────
    CLONE_DIR: str = "/tmp/codequery_repos"

    # ── Security ─────────────────────────────────────────
    SECRET_KEY: str = "change-me-in-production"
    API_KEY: str = ""  # optional API key auth

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = True


@lru_cache()
def get_settings() -> Settings:
    """Cached settings singleton."""
    return Settings()


settings = get_settings()
