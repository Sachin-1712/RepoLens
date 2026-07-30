"""
Application configuration using Pydantic Settings.
All values are loaded from environment variables (or .env file).
"""

from pydantic import field_validator, model_validator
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

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def normalize_db_url(cls, v: str) -> str:
        if not v:
            return v
        if v.startswith("https://") or v.startswith("http://"):
            raise ValueError(
                f"Invalid DATABASE_URL. You provided a website URL ('{v}') instead of a PostgreSQL connection URI. "
                "It must start with 'postgresql+asyncpg://' or 'postgres://'."
            )
        if v.startswith("postgres://"):
            v = v.replace("postgres://", "postgresql+asyncpg://", 1)
        elif v.startswith("postgresql://") and "+asyncpg" not in v:
            v = v.replace("postgresql://", "postgresql+asyncpg://", 1)

        # Ensure Supabase connections use SSL
        if ("supabase.com" in v or "supabase.co" in v) and "ssl=" not in v:
            connector = "&" if "?" in v else "?"
            v = f"{v}{connector}ssl=require"

        return v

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
    LLM_MODEL: str = "gemini-2.0-flash"  # Gemini model name
    GEMINI_MODEL: str = "gemini-2.0-flash"  # Agent Gemini model name
    ENV: str = "development"  # development | production

    @model_validator(mode="after")
    def validate_production_settings(self) -> "Settings":
        """Enforce production Vertex AI requirement and model settings."""
        if not self.GEMINI_MODEL:
            raise ValueError("GEMINI_MODEL setting cannot be empty.")

        if self.ENV == "production":
            if not self.USE_VERTEX_AI:
                raise ValueError("Production environment (ENV=production) requires USE_VERTEX_AI=True with Vertex AI ADC authentication.")
            if not self.GCP_LOCATION:
                raise ValueError("Vertex AI requires GCP_LOCATION setting (e.g. 'us-central1').")
        return self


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
