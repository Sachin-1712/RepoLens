from pathlib import PureWindowsPath
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.api.repositories import ensure_repository_mutations_allowed
from app.database import get_db
from app.models.code_chunk import CodeChunk
from app.models.repository import Repository
from app.models.source_file import SourceFile
from app.schemas.workspace import (
    ArchitectureResponse, FileContentResponse, RepositoryDocsResponse,
    RepositoryFilesResponse, SyncResponse,
)
from app.services.architecture import build_architecture_graph, build_repository_docs
from app.services.evidence import slice_source_lines
from app.services.ingestion import IngestionService
from app.services.local_store import get_local_store
from app.services.reindexer import compute_file_sha256

router = APIRouter(prefix="/repositories", tags=["Workspace"])


async def _repository(db, repo_id, ready=True):
    repo = await db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(404, "Repository not found")
    if ready and repo.status != "ready":
        raise HTTPException(400, "Repository is not ready")
    return repo


async def _sources(db, repo_id, path=None):
    statement = select(SourceFile).where(SourceFile.repository_id == repo_id)
    if path is not None:
        statement = statement.where(SourceFile.file_path == path)
    rows = await db.scalars(statement.order_by(SourceFile.file_path))
    sources = {row.file_path: row.content for row in rows}
    if sources:
        return sources, True
    if path is not None and await db.scalar(
        select(SourceFile.id).where(SourceFile.repository_id == repo_id).limit(1)
    ) is not None:
        return {}, True

    chunks = select(CodeChunk.file_path, CodeChunk.line_start, CodeChunk.chunk_text).where(
        CodeChunk.repository_id == repo_id
    )
    if path is not None:
        chunks = chunks.where(CodeChunk.file_path == path)
    files = {}
    for filename, start, text in await db.execute(
        chunks.order_by(CodeChunk.file_path, CodeChunk.line_start, CodeChunk.id)
    ):
        lines = files.setdefault(filename, [])
        offset = max(0, start - 1) if start else len(lines)
        lines.extend([""] * max(0, offset - len(lines)))
        lines.extend(text.splitlines()[len(lines) - offset:])
    return {name: "\n".join(lines) for name, lines in files.items()}, False


def _required(value, label="Repository"):
    if value is None:
        raise HTTPException(404, f"{label} not found")
    return value


def _relative_path(path):
    # Windows parsing also catches drive letters, UNC shares and backslash traversal.
    parsed = PureWindowsPath(path)
    if not path.strip() or "\x00" in path or parsed.anchor or ".." in parsed.parts:
        raise HTTPException(400, "Expected a relative repository path")
    return parsed.as_posix()


@router.get("/{repo_id}/docs", response_model=RepositoryDocsResponse)
async def docs(repo_id: int, db: AsyncSession = Depends(get_db)):
    store = get_local_store()
    if store is not None:
        return _required(await run_in_threadpool(store.get_docs, repo_id))
    repo = await _repository(db, repo_id)
    sources, _ = await _sources(db, repo_id)
    result = await run_in_threadpool(
        build_repository_docs, sources, commit_sha=repo.commit_sha,
        skipped_files=(repo.indexed_scope or {}).get("skipped_files", 0), languages=repo.languages,
    )
    return dict(result, repository_id=repo_id, repository_name=repo.name, commit_sha=repo.commit_sha)


@router.get("/{repo_id}/architecture", response_model=ArchitectureResponse)
async def architecture(repo_id: int, db: AsyncSession = Depends(get_db)):
    store = get_local_store()
    if store is not None:
        return _required(await run_in_threadpool(store.get_architecture, repo_id))
    repo = await _repository(db, repo_id)
    sources, _ = await _sources(db, repo_id)
    result = await run_in_threadpool(build_architecture_graph, sources, commit_sha=repo.commit_sha)
    return dict(result, repository_id=repo_id, repository_name=repo.name, commit_sha=repo.commit_sha)


@router.get("/{repo_id}/files", response_model=RepositoryFilesResponse)
async def files(repo_id: int, db: AsyncSession = Depends(get_db)):
    store = get_local_store()
    if store is not None:
        repo_data = _required(await run_in_threadpool(store.get_repository, repo_id))
        commit = repo_data.get("commit_sha")
        rows = await run_in_threadpool(store.get_source_files, repo_id)
        sources = {row["file_path"]: row["content"] for row in rows}
        verified = True
    else:
        repo = await _repository(db, repo_id)
        commit = repo.commit_sha
        sources, verified = await _sources(db, repo_id)
    result = await run_in_threadpool(build_repository_docs, sources, commit_sha=commit)
    entries = [
        dict(module, symbol_count=len(module["symbols"]),
             sha256=compute_file_sha256(sources[module["file_path"]]) if verified else None)
        for module in result["modules"]
    ]
    return RepositoryFilesResponse(repository_id=repo_id, commit_sha=commit,
                                   total_files=len(entries), files=entries)


@router.get("/{repo_id}/files/content", response_model=FileContentResponse)
async def file_content(repo_id: int, path: str = "", start_line: int = 1,
                       end_line: Optional[int] = None, db: AsyncSession = Depends(get_db)):
    path = _relative_path(path)
    if start_line < 1 or (end_line is not None and end_line < start_line):
        raise HTTPException(400, "Invalid line range")
    store = get_local_store()
    try:
        if store is not None:
            content = _required(await run_in_threadpool(
                store.get_file_content, repo_id, path, start_line, end_line
            ), "File")
            # A range past the end of the file selects nothing, so it verifies nothing.
            return dict(content, verified=content.get("verified", True) and bool(content["lines"]))
        repo = await _repository(db, repo_id)
        sources, verified = await _sources(db, repo_id, path)
        source = _required(sources.get(path), "File")
        span = slice_source_lines(source, start_line, end_line)
        module = build_repository_docs(sources, commit_sha=repo.commit_sha)["modules"][0]
        return dict(span, repository_id=repo_id, file_path=path, language=module["language"],
                    commit_sha=repo.commit_sha, symbols=module["symbols"],
                    verified=verified and bool(span["lines"]))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/{repo_id}/sync", response_model=SyncResponse)
async def sync(repo_id: int, background_tasks: BackgroundTasks, force: bool = Query(False),
               db: AsyncSession = Depends(get_db)):
    ensure_repository_mutations_allowed()
    store = get_local_store()
    if store is not None:
        _required(await run_in_threadpool(store.get_repository, repo_id))
        try:
            return _required(await run_in_threadpool(store.sync_repo, repo_id, force=force))
        except (ValueError, OSError) as exc:
            raise HTTPException(409, "Repository source is unavailable") from exc
    repo = await _repository(db, repo_id, ready=False)
    # The worker always rebuilds the whole index, so `force` changes nothing here.
    repo.status = "pending"
    await db.commit()
    job_id = IngestionService.queue_analysis(repo.id, background_tasks)
    return SyncResponse(repository_id=repo_id, status="pending", previous_commit_sha=repo.commit_sha,
                        commit_sha=repo.commit_sha, job_id=job_id, message="Full re-analysis queued")
