"""
Alembic env.py – runs migrations against the CodeQuery database.
Configured for both online (direct DB) and offline (SQL script) modes.
"""

from logging.config import fileConfig
from sqlalchemy import engine_from_config, pool
from alembic import context

# Import our models so Alembic can detect them
from app.database import Base
from app.models import Repository, CodeChunk, Question, AnalysisJob, SourceFile  # noqa: F401
from app.config import settings

config = context.config

# SQLAlchemy 2.1 treats bare postgresql:// as psycopg3; normalize to psycopg2.
sync_url = settings.DATABASE_URL_SYNC
if sync_url.startswith("postgresql://"):
    sync_url = sync_url.replace("postgresql://", "postgresql+psycopg2://", 1)
elif sync_url.startswith("postgres://"):
    sync_url = sync_url.replace("postgres://", "postgresql+psycopg2://", 1)

# Override sqlalchemy.url with our settings
config.set_main_option("sqlalchemy.url", sync_url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode (generate SQL scripts)."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode (direct DB connection)."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
