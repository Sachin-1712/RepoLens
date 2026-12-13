"""
Application configuration using Pydantic Settings.
All values are loaded from environment variables (or .env file).
"""

import tempfile
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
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

        # Neon exposes libpq-style parameters in its standard connection URI.
        # asyncpg calls the TLS parameter `ssl` and does not accept either
        # `sslmode` or `channel_binding` as keyword arguments.
        parsed = urlsplit(v)
        normalized_query: list[tuple[str, str]] = []
        for key, value in parse_qsl(parsed.query, keep_blank_values=True):
            if key == "channel_binding":
                continue
            normalized_query.append(("ssl" if key == "sslmode" else key, value))
        v = urlunsplit(parsed._replace(query=urlencode(normalized_query)))

        # Ensure Supabase connections use SSL
        if ("supabase.com" in v or "supabase.co" in v) and "ssl=" not in v:
            connector = "&" if "?" in v else "?"
            v = f"{v}{connector}ssl=require"

        return v

    @staticmethod
    def _sync_url_from_async(async_url: str) -> str:
        """Build the psycopg2/Alembic URL from the primary async URL."""
        sync_url = async_url.replace("postgresql+asyncpg://", "postgresql://", 1)
        sync_url = sync_url.replace("postgres://", "postgresql://", 1)
        sync_url = sync_url.replace("ssl=require", "sslmode=require")
        return sync_url

    # ── Redis / Celery ───────────────────────────────────
    REDIS_URL: str = "redis://redis:6379/0"
    USE_CELERY: bool = False

    # ── Local workspace (SQLite, no Postgres or Docker) ──
    LOCAL_WORKSPACE_DIR: str = ""
    ENABLE_LOCAL_STORE: bool = False

    # ── AI / Embeddings ──────────────────────────────────
    # Switch to Vertex AI in production or Gemini API Key in dev.
    GEMINI_API_KEY: str = ""
    USE_VERTEX_AI: bool = False
    GCP_PROJECT: str = ""
    GCP_LOCATION: str = "us-central1"
    EMBEDDING_MODEL: str = "sentence-transformers/all-MiniLM-L6-v2"  # fastembed supported model
    EMBEDDING_DIMENSION: int = 384  # dimension for all-MiniLM-L6-v2
    LLM_MODEL: str = "gemini-3.6-flash"  # Classic RAG generation model
    GEMINI_MODEL: str = "gemini-3.6-flash"  # ADK agent model
    ADK_FALLBACK_MODEL: str = "gemini-3.5-flash-lite"
    LLM_REQUEST_TIMEOUT_SECONDS: float = 12.0
    ADK_ENABLED: bool = False
    DEMO_READ_ONLY: bool = False
    ENV: str = "development"  # development | production

    @model_validator(mode="after")
    def validate_production_settings(self) -> "Settings":
        """Enforce production Vertex AI requirement and model settings."""
        # Render only needs one database secret. If the optional sync URL was not
        # supplied, Pydantic still has the local Compose default (host `db`).
        # Derive the migration/worker URL from the primary production URL so an
        # absent duplicate secret cannot silently target the Docker-only host.
        if (
            "@db:" in self.DATABASE_URL_SYNC
            and self.DATABASE_URL
            and "@db:" not in self.DATABASE_URL
        ):
            self.DATABASE_URL_SYNC = self._sync_url_from_async(self.DATABASE_URL)

        if not self.GEMINI_MODEL:
            raise ValueError("GEMINI_MODEL setting cannot be empty.")

        if self.USE_VERTEX_AI:
            if not self.GCP_PROJECT:
                raise ValueError("Vertex AI requires GCP_PROJECT.")
            if not self.GCP_LOCATION:
                raise ValueError("Vertex AI requires GCP_LOCATION setting (e.g. 'us-central1').")
        return self


    # ── Git clone directory ──────────────────────────────
    CLONE_DIR: str = str(Path(tempfile.gettempdir()) / "repolens_repos")
    MAX_REPOSITORY_FILES: int = 5000
    MAX_FILE_BYTES: int = 1_000_000
    MAX_TOTAL_SOURCE_BYTES: int = 50_000_000

    # ── Security ─────────────────────────────────────────
    SECRET_KEY: str = "change-me-in-production"
    API_KEY: str = ""  # optional API key auth

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


@lru_cache()
def get_settings() -> Settings:
    """Cached settings singleton."""
    return Settings()


settings = get_settings()
