"""
Repository CRUD endpoints.

POST   /repos          – Create a new repository and queue analysis
GET    /repos          – List all repositories (with filters & pagination)
GET    /repos/{id}     – Get a single repository
PUT    /repos/{id}     – Update / re-analyse a repository
DELETE /repos/{id}     – Delete a repository and all associated data
"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status, BackgroundTasks
from sqlalchemy import select, func as sa_func
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.database import get_db
from app.config import settings
from app.models.repository import Repository
from app.models.code_chunk import CodeChunk
from app.models.question import Question
from app.schemas.repository import (
    RepositoryCreate,
    RepositoryCreateResponse,
    RepositoryDeleteResponse,
    RepositoryListResponse,
    RepositoryResponse,
    RepositoryUpdate,
)
from app.services.ingestion import IngestionService
from app.services.local_store import get_local_store

router = APIRouter(prefix="/repositories", tags=["Repositories"])


def ensure_repository_mutations_allowed() -> None:
    """Protect the public portfolio index from anonymous mutation."""
    if settings.DEMO_READ_ONLY:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "Public demo is read-only",
                "message": "Repository indexing and deletion are disabled on this deployment.",
            },
        )


# ─── POST /repositories ─────────────────────────────────

@router.post(
    "",
    response_model=RepositoryCreateResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Add a new repository for analysis",
)
async def create_repository(
    payload: RepositoryCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> RepositoryCreateResponse:
    ensure_repository_mutations_allowed()
    store = get_local_store()
    if store is not None:
        existing_list = await run_in_threadpool(store.list_repositories, None, None, 500, 0)
        for existing in existing_list["repositories"]:
            if existing["repo_url"] == payload.repo_url:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "error": "Repository already exists",
                        "repository_id": existing["id"],
                    },
                )
        repo_name = payload.name or payload.repo_url.rstrip("/").split("/")[-1]
        try:
            clone_dir = await run_in_threadpool(
                IngestionService.clone_repository, payload.repo_url, payload.branch
            )
            created = await run_in_threadpool(
                store.index_local_repo,
                clone_dir,
                name=repo_name,
                repo_url=payload.repo_url,
                branch=payload.branch,
            )
        except RuntimeError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"error": "Repository clone failed", "message": str(exc)},
            ) from exc
        return RepositoryCreateResponse(
            **RepositoryResponse.model_validate(created).model_dump(),
            message="Repository indexed in local workspace",
            job_id="local-sync",
        )

    # Check for duplicates
    result = await db.execute(
        select(Repository).where(Repository.repo_url == payload.repo_url)
    )
    existing = result.scalar_one_or_none()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": "Repository already exists",
                "repository_id": existing.id,
            },
        )

    # Derive name from URL if not provided
    repo_name = payload.name or payload.repo_url.rstrip("/").split("/")[-1]

    new_repo = Repository(
        name=repo_name,
        repo_url=payload.repo_url,
        branch=payload.branch,
        status="pending",
    )
    db.add(new_repo)
    # Commit before dispatching work so an external Celery worker (or the
    # in-process fallback) can always see the new row.
    await db.commit()
    await db.refresh(new_repo)

    # Queue the background ingestion job
    job_id = IngestionService.queue_analysis(new_repo.id, background_tasks)

    return RepositoryCreateResponse(
        **RepositoryResponse.model_validate(new_repo).model_dump(),
        message="Repository analysis job queued",
        job_id=job_id,
    )


# ─── GET /repositories ──────────────────────────────────

@router.get(
    "",
    response_model=RepositoryListResponse,
    summary="List all repositories",
)
async def list_repositories(
    status_filter: Optional[str] = Query(
        None, alias="status", description="Filter by status"
    ),
    search: Optional[str] = Query(None, description="Search by name or URL"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> RepositoryListResponse:
    store = get_local_store()
    if store is not None:
        data = await run_in_threadpool(
            store.list_repositories, status_filter, search, limit, offset
        )
        return RepositoryListResponse(
            total=data["total"],
            limit=data["limit"],
            offset=data["offset"],
            repositories=[
                RepositoryResponse.model_validate(r) for r in data["repositories"]
            ],
        )

    query = select(Repository)

    if status_filter:
        query = query.where(Repository.status == status_filter)
    if search:
        query = query.where(
            Repository.name.ilike(f"%{search}%")
            | Repository.repo_url.ilike(f"%{search}%")
        )

    # Count total
    count_query = select(sa_func.count()).select_from(query.subquery())
    total = (await db.execute(count_query)).scalar() or 0

    # Fetch page
    query = query.order_by(Repository.created_at.desc()).offset(offset).limit(limit)
    result = await db.execute(query)
    repos = result.scalars().all()

    return RepositoryListResponse(
        total=total,
        limit=limit,
        offset=offset,
        repositories=[RepositoryResponse.model_validate(r) for r in repos],
    )


# ─── GET /repositories/{id} ─────────────────────────────

@router.get(
    "/{repo_id}",
    response_model=RepositoryResponse,
    summary="Get repository details",
)
async def get_repository(
    repo_id: int,
    db: AsyncSession = Depends(get_db),
) -> RepositoryResponse:
    store = get_local_store()
    if store is not None:
        repo = await run_in_threadpool(store.get_repository, repo_id)
        if not repo:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "Repository not found", "repository_id": repo_id},
            )
        return RepositoryResponse.model_validate(repo)

    result = await db.execute(
        select(Repository).where(Repository.id == repo_id)
    )
    repo = result.scalar_one_or_none()

    if not repo:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Repository not found", "repository_id": repo_id},
        )

    return RepositoryResponse.model_validate(repo)


# ─── PUT /repositories/{id} ─────────────────────────────

@router.put(
    "/{repo_id}",
    response_model=RepositoryCreateResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Update or re-analyse a repository",
)
async def update_repository(
    repo_id: int,
    payload: RepositoryUpdate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> RepositoryCreateResponse:
    ensure_repository_mutations_allowed()
    store = get_local_store()
    if store is not None:
        repo = await run_in_threadpool(store.get_repository, repo_id)
        if not repo:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "Repository not found", "repository_id": repo_id},
            )
        job_id = None
        message = "Repository up to date"
        if payload.action == "reanalyze":
            sync_result = await run_in_threadpool(store.sync_repo, repo_id, True)
            repo = await run_in_threadpool(store.get_repository, repo_id)
            message = sync_result.get("message", "Re-analysis completed")
            job_id = sync_result.get("job_id")
        return RepositoryCreateResponse(
            **RepositoryResponse.model_validate(repo).model_dump(),
            message=message,
            job_id=job_id,
        )

    result = await db.execute(
        select(Repository).where(Repository.id == repo_id)
    )
    repo = result.scalar_one_or_none()

    if not repo:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Repository not found", "repository_id": repo_id},
        )

    if payload.name:
        repo.name = payload.name
    if payload.branch:
        repo.branch = payload.branch

    job_id = None
    message = "Repository updated"
    if payload.action == "reanalyze":
        repo.status = "pending"
        message = "Re-analysis job queued"

    # Persist the requested branch/status before a worker opens its own
    # database connection.
    await db.commit()
    await db.refresh(repo)
    if payload.action == "reanalyze":
        job_id = IngestionService.queue_analysis(repo.id, background_tasks)

    return RepositoryCreateResponse(
        **RepositoryResponse.model_validate(repo).model_dump(),
        message=message,
        job_id=job_id,
    )


# ─── DELETE /repositories/{id} ──────────────────────────

@router.delete(
    "/{repo_id}",
    response_model=RepositoryDeleteResponse,
    summary="Delete a repository and all associated data",
)
async def delete_repository(
    repo_id: int,
    db: AsyncSession = Depends(get_db),
) -> RepositoryDeleteResponse:
    ensure_repository_mutations_allowed()
    store = get_local_store()
    if store is not None:
        deleted = await run_in_threadpool(store.delete_repository, repo_id)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "Repository not found", "repository_id": repo_id},
            )
        return RepositoryDeleteResponse.model_validate(deleted)

    result = await db.execute(
        select(Repository).where(Repository.id == repo_id)
    )
    repo = result.scalar_one_or_none()

    if not repo:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Repository not found", "repository_id": repo_id},
        )

    # Count related objects before deleting (for the response)
    chunks_count = (
        await db.execute(
            select(sa_func.count())
            .select_from(CodeChunk)
            .where(CodeChunk.repository_id == repo_id)
        )
    ).scalar() or 0

    questions_count = (
        await db.execute(
            select(sa_func.count())
            .select_from(Question)
            .where(Question.repository_id == repo_id)
        )
    ).scalar() or 0

    await db.delete(repo)

    return RepositoryDeleteResponse(
        message="Repository and all associated data deleted successfully",
        repository_id=repo_id,
        deleted_items={
            "code_chunks": chunks_count,
            "questions": questions_count,
        },
    )
