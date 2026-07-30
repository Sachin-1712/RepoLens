"""
Async database engine, session factory, and dependency for FastAPI.
"""

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase
from app.config import settings


import socket

db_url = settings.DATABASE_URL
if "@db:" in db_url:
    try:
        socket.gethostbyname("db")
    except socket.gaierror:
        # Running outside docker container; replace 'db' with 'localhost'
        db_url = db_url.replace("@db:", "@localhost:")

# ── Async engine ────────────────────────────────────────────
connect_args = {}
if "supabase" in db_url or "pooler" in db_url:
    connect_args["statement_cache_size"] = 0
    connect_args["prepared_statement_cache_size"] = 0

engine = create_async_engine(
    db_url,
    echo=settings.DEBUG,
    future=True,
    pool_size=20,
    max_overflow=10,
    connect_args=connect_args,
)

# ── Session factory ─────────────────────────────────────────
async_session = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


# ── Declarative base ────────────────────────────────────────
class Base(DeclarativeBase):
    pass


# ── FastAPI dependency ──────────────────────────────────────
async def get_db() -> AsyncSession:  # type: ignore[misc]
    """Yield a database session and ensure it is closed after each request."""
    async with async_session() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
