"""
Celery background task: full repository analysis pipeline.

Steps:
  1. Clone the repository
  2. Discover code files
  3. Diff against the stored snapshot; parse & chunk added or modified files
  4. Generate vector embeddings
  5. Store source files, chunks + embeddings in PostgreSQL
  6. Update repository status → ready
"""

import logging
import socket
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

# Name the installed driver: SQLAlchemy 2.1 made psycopg 3 the default for
# plain postgresql:// URLs.
sync_engine = create_engine(
    sync_db_url.replace("postgresql://", "postgresql+psycopg2://", 1), echo=False
)
SyncSessionLocal = sessionmaker(bind=sync_engine, expire_on_commit=False)


@celery_app.task(bind=True, name="analyze_repository")
def analyze_repository_task(self, repo_id: int) -> dict:
    """Celery task that runs the full analysis pipeline."""
    # Lazy imports to avoid circular deps
    from app.models.repository import Repository
    from app.models.code_chunk import CodeChunk
    from app.models.analysis_job import AnalysisJob
    from app.models.source_file import SourceFile
    from app.services.architecture import build_indexed_scope
    from app.services.ingestion import IngestionService
    from app.services.chunking import ChunkingService
    from app.services.embedding import EmbeddingService
    from app.services.evidence import split_source_lines
    from app.services.reindexer import compute_file_sha256, diff_file_hashes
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
        commit_sha = IngestionService.get_head_commit_sha(clone_dir)

        # ── Step 2: Discover files ───────────────────────
        if settings.USE_CELERY and self.request.id:
            self.update_state(
                state="PROGRESS",
                meta={"step": "discovering", "progress": 20},
            )
        job.progress_percentage = 20
        db.commit()

        code_files, skipped_files = IngestionService.discover_with_scope(clone_dir)
        sources: dict[str, str] = {}
        for fpath in code_files:
            content = IngestionService.read_file_safe(fpath)
            if content is None:
                skipped_files += 1
            else:
                sources[fpath.relative_to(repo_root).as_posix()] = content

        # ── Step 3: Chunk ────────────────────────────────
        if settings.USE_CELERY and self.request.id:
            self.update_state(
                state="PROGRESS",
                meta={"step": "chunking", "progress": 40},
            )
        job.progress_percentage = 40
        db.commit()

        stored_hashes = {
            row.file_path: row.sha256
            for row in db.query(SourceFile.file_path, SourceFile.sha256).filter(
                SourceFile.repository_id == repo_id
            )
        }
        current_hashes = {
            path: compute_file_sha256(content) for path, content in sources.items()
        }
        diff = diff_file_hashes(stored_hashes, current_hashes)
        fresh_paths = diff.added + diff.modified

        all_chunks = []
        for path in fresh_paths:
            all_chunks.extend(ChunkingService.chunk_content(
                path, sources[path], ChunkingService.detect_language(path)
            ))

        logger.info(
            "Files: %d added, %d modified, %d deleted, %d unchanged; new chunks: %d",
            len(diff.added), len(diff.modified), len(diff.deleted),
            len(diff.unchanged), len(all_chunks),
        )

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

        # Re-analysis replaces the rows of changed files in one transaction, and
        # keeps the chunks and embeddings of unchanged ones.
        stale_chunks = db.query(CodeChunk).filter(CodeChunk.repository_id == repo_id)
        if stored_hashes:
            stale_paths = diff.modified + diff.deleted
            stale_chunks = stale_chunks.filter(CodeChunk.file_path.in_(stale_paths))
            db.query(SourceFile).filter(
                SourceFile.repository_id == repo_id,
                SourceFile.file_path.in_(stale_paths),
            ).delete(synchronize_session=False)
        # Without a stored snapshot every chunk predates it and must go.
        stale_chunks.delete(synchronize_session=False)

        for path in fresh_paths:
            db.add(SourceFile(
                repository_id=repo_id,
                file_path=path,
                content=sources[path],
                sha256=current_hashes[path],
                line_count=len(split_source_lines(sources[path])),
                language=ChunkingService.detect_language(path),
            ))

        for chunk_data, emb in zip(all_chunks, embeddings):
            db_chunk = CodeChunk(
                repository_id=repo_id,
                file_path=chunk_data.file_path,
                chunk_text=chunk_data.chunk_text,
                chunk_type=chunk_data.chunk_type,
                line_start=chunk_data.line_start,
                line_end=chunk_data.line_end,
                language=chunk_data.language,
                symbol_name=chunk_data.symbol_name,
                docstring=chunk_data.docstring,
                embedding=emb,
            )
            db.add(db_chunk)

        # ── Step 6: Finalise ─────────────────────────────
        repo.status = "ready"
        scope = build_indexed_scope(sources, skipped_files)
        repo.total_files = scope["indexed_files"]
        repo.total_lines = scope["total_lines"]
        repo.languages = scope["languages"]
        repo.indexed_scope = scope
        repo.commit_sha = commit_sha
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
