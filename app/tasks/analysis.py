"""
Celery background task: full repository analysis pipeline.

Steps:
  1. Clone the repository
  2. Discover code files
  3. Parse & chunk each file
  4. Generate vector embeddings
  5. Store chunks + embeddings in PostgreSQL
  6. Update repository status → ready
"""

import logging
import socket
from collections import defaultdict
from datetime import datetime, timezone
from uuid import uuid4

from celery import Celery
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session

from app.config import settings

logger = logging.getLogger(__name__)

# ── Celery app ───────────────────────────────────────────
celery_app = Celery(
    "codequery",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_track_started=True,
    worker_prefetch_multiplier=1,  # one task at a time per worker
)

# ── Sync engine (Celery workers are synchronous) ─────────
sync_db_url = settings.DATABASE_URL_SYNC
if "@db:" in sync_db_url:
    try:
        socket.gethostbyname("db")
    except socket.gaierror:
        sync_db_url = sync_db_url.replace("@db:", "@localhost:")

sync_engine = create_engine(sync_db_url, echo=False)
SyncSessionLocal = sessionmaker(bind=sync_engine, expire_on_commit=False)


@celery_app.task(bind=True, name="analyze_repository")
def analyze_repository_task(self, repo_id: int) -> dict:
    """Celery task that runs the full analysis pipeline."""
    # Lazy imports to avoid circular deps
    from app.models.repository import Repository
    from app.models.code_chunk import CodeChunk
    from app.models.analysis_job import AnalysisJob
    from app.services.ingestion import IngestionService
    from app.services.chunking import ChunkingService
    from app.services.embedding import EmbeddingService
    from pathlib import Path

    db: Session = SyncSessionLocal()
    clone_dir: str | None = None

    try:
        # ── Fetch repo ───────────────────────────────────
        repo = db.query(Repository).filter(Repository.id == repo_id).first()
        if not repo:
            raise ValueError(f"Repository {repo_id} not found")

        # ── Create / update analysis job ─────────────────
        job = AnalysisJob(
            repository_id=repo_id,
            status="processing",
            task_id=self.request.id or f"local-{uuid4()}",
            progress_percentage=0,
            started_at=datetime.now(timezone.utc),
        )
        db.add(job)
        repo.status = "analyzing"
        db.commit()

        # ── Step 1: Clone ────────────────────────────────
        if settings.USE_CELERY and self.request.id:
            self.update_state(
                state="PROGRESS",
                meta={"step": "cloning", "progress": 10},
            )
        job.progress_percentage = 10
        db.commit()

        clone_dir = IngestionService.clone_repository(
            repo.repo_url, repo.branch
        )
        repo_root = Path(clone_dir)

        # ── Step 2: Discover files ───────────────────────
        if settings.USE_CELERY and self.request.id:
            self.update_state(
                state="PROGRESS",
                meta={"step": "discovering", "progress": 20},
            )
        job.progress_percentage = 20
        db.commit()

        code_files = IngestionService.discover_code_files(clone_dir)

        # ── Step 3: Chunk ────────────────────────────────
        if settings.USE_CELERY and self.request.id:
            self.update_state(
                state="PROGRESS",
                meta={"step": "chunking", "progress": 40},
            )
        job.progress_percentage = 40
        db.commit()

        all_chunks = []
        for fpath in code_files:
            chunks = ChunkingService.chunk_file(fpath, repo_root)
            all_chunks.extend(chunks)

        logger.info("Total chunks: %d", len(all_chunks))

        # ── Step 4: Embed ────────────────────────────────
        if settings.USE_CELERY and self.request.id:
            self.update_state(
                state="PROGRESS",
                meta={"step": "embedding", "progress": 60},
            )
        job.progress_percentage = 60
        db.commit()

        texts = [c.chunk_text for c in all_chunks]
        embeddings = EmbeddingService.generate_embeddings_batch(texts)

        # ── Step 5: Store ────────────────────────────────
        if settings.USE_CELERY and self.request.id:
            self.update_state(
                state="PROGRESS",
                meta={"step": "storing", "progress": 85},
            )
        job.progress_percentage = 85
        db.commit()

        # Re-analysis replaces the old index atomically instead of duplicating chunks.
        db.query(CodeChunk).filter(CodeChunk.repository_id == repo_id).delete(
            synchronize_session=False
        )

        for chunk_data, emb in zip(all_chunks, embeddings):
            db_chunk = CodeChunk(
                repository_id=repo_id,
                file_path=chunk_data.file_path,
                chunk_text=chunk_data.chunk_text,
                chunk_type=chunk_data.chunk_type,
                line_start=chunk_data.line_start,
                line_end=chunk_data.line_end,
                language=chunk_data.language,
                embedding=emb,
            )
            db.add(db_chunk)

        # ── Step 6: Finalise ─────────────────────────────
        repo.status = "ready"
        repo.total_files = len(code_files)
        language_stats = defaultdict(lambda: {"files": 0, "lines": 0})
        total_lines = 0
        for source_file in code_files:
            try:
                line_count = len(
                    source_file.read_text(encoding="utf-8", errors="ignore").splitlines()
                )
            except OSError:
                line_count = 0
            language = ChunkingService.EXTENSION_LANG_MAP.get(
                source_file.suffix.lower(),
                "markdown" if source_file.name.upper().startswith("README") else "text",
            )
            language_stats[language]["files"] += 1
            language_stats[language]["lines"] += line_count
            total_lines += line_count

        repo.total_lines = total_lines
        repo.languages = {
            language: {
                **values,
                "percentage": round(
                    (values["lines"] / total_lines * 100) if total_lines else 0,
                    1,
                ),
            }
            for language, values in language_stats.items()
        }
        repo.analyzed_at = datetime.now(timezone.utc)

        job.status = "completed"
        job.progress_percentage = 100
        job.completed_at = datetime.now(timezone.utc)
        db.commit()

        logger.info("Analysis complete for repo %d", repo_id)
        return {"status": "completed", "repo_id": repo_id}

    except Exception as exc:
        logger.exception("Analysis failed for repo %d", repo_id)
        db.rollback()
        repo = db.query(Repository).filter(Repository.id == repo_id).first()
        if repo:
            repo.status = "failed"

        # Update job if it exists
        job_q = (
            db.query(AnalysisJob)
            .filter(AnalysisJob.repository_id == repo_id)
            .order_by(AnalysisJob.created_at.desc())
            .first()
        )
        if job_q:
            job_q.status = "failed"
            job_q.error_message = str(exc)

        db.commit()
        raise

    finally:
        db.close()
        if clone_dir:
            IngestionService.cleanup(clone_dir)
