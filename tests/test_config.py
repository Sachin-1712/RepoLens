"""Configuration behavior for local and hosted deployments."""

from app.config import Settings


def test_sync_database_url_is_derived_for_hosted_database():
    settings = Settings(
        _env_file=None,
        ENV="production",
        DATABASE_URL=(
            "postgresql+asyncpg://demo:secret@neon.example/repolens"
            "?ssl=require"
        ),
    )

    assert settings.DATABASE_URL_SYNC == (
        "postgresql://demo:secret@neon.example/repolens?sslmode=require"
    )


def test_neon_standard_url_is_normalized_for_asyncpg():
    settings = Settings(
        _env_file=None,
        ENV="production",
        DATABASE_URL=(
            "postgresql://demo:secret@neon.example/repolens"
            "?sslmode=require&channel_binding=require"
        ),
    )

    assert settings.DATABASE_URL == (
        "postgresql+asyncpg://demo:secret@neon.example/repolens?ssl=require"
    )
    assert settings.DATABASE_URL_SYNC == (
        "postgresql://demo:secret@neon.example/repolens?sslmode=require"
    )


def test_explicit_sync_database_url_is_preserved():
    settings = Settings(
        _env_file=None,
        ENV="production",
        DATABASE_URL="postgresql+asyncpg://demo:secret@async.example/repolens",
        DATABASE_URL_SYNC="postgresql://demo:secret@sync.example/repolens",
    )

    assert settings.DATABASE_URL_SYNC == (
        "postgresql://demo:secret@sync.example/repolens"
    )
