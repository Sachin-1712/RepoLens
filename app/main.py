"""
CodeQuery API – FastAPI application entry point.
"""

import logging
import pathlib
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.api import repositories, questions, analysis, agent, workspace, wiki
from app.config import settings
from app.database import engine, Base
from app.services.local_store import get_local_store

logger = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO if not settings.DEBUG else logging.DEBUG,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)


from sqlalchemy import text

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Ensure vector extension is available on startup when using PostgreSQL."""
    if get_local_store() is None:
        try:
            async with engine.begin() as conn:
                await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        except Exception as exc:
            logger.warning("Could not initialize vector extension on startup: %s", exc)
    yield


app = FastAPI(
    title=settings.APP_NAME,
    description=(
        "AI-Powered Code Intelligence API – ingest GitHub repositories "
        "and ask natural-language questions about the code using RAG."
    ),
    version=settings.APP_VERSION,
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

# ── CORS ─────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Routers ──────────────────────────────────────────────
app.include_router(
    repositories.router, prefix="/api/v1", tags=["Repositories"]
)
app.include_router(
    questions.router, prefix="/api/v1", tags=["Questions"]
)
app.include_router(
    analysis.router, prefix="/api/v1", tags=["Analysis"]
)
app.include_router(
    agent.router, prefix="/api/v1", tags=["ADK Agent"]
)
app.include_router(
    workspace.router, prefix="/api/v1", tags=["Workspace"]
)
app.include_router(
    wiki.router, prefix="/api/v1", tags=["Wiki & Diagrams"]
)


# ── Root redirect to docs ────────────────────────────────
@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse(url="/ui/", status_code=307)


# ── Frontend UI (served at /ui) ──────────────────────────
_root_dir = pathlib.Path(__file__).resolve().parent.parent
_web_dist_dir = _root_dir / "web" / "dist"
_frontend_dir = _root_dir / "frontend"
_ui_dir = _web_dist_dir if (_web_dist_dir / "index.html").is_file() else _frontend_dir
if _ui_dir.is_dir():
    app.mount("/ui", StaticFiles(directory=str(_ui_dir), html=True), name="ui")
