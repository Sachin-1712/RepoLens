"""
Question / QA endpoints.

POST   /repositories/{id}/questions  – Ask a question about a repo
GET    /repositories/{id}/questions  – Get question history for a repo
GET    /questions/{id}               – Get a single question with full answer
DELETE /questions/{id}               – Delete a question
"""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, func as sa_func
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.database import get_db
from app.models.question import Question
from app.models.repository import Repository
from app.schemas.question import (
    QuestionCreate,
    QuestionDeleteResponse,
    QuestionListResponse,
    QuestionResponse,
    SourceReference,
)
from app.services.local_store import get_local_store

router = APIRouter(tags=["Questions"])


# ─── helpers ─────────────────────────────────────────────

def _to_response(q: Question) -> QuestionResponse:
    """Map ORM question → Pydantic response."""
    sources = []
    commit_sha = None
    if q.sources:
        for s in q.sources:
            if commit_sha is None and s.get("commit_sha"):
                commit_sha = s.get("commit_sha")
            sources.append(SourceReference(
                file=s.get("file", ""),
                line_start=s.get("line_start", 0),
                line_end=s.get("line_end", 0),
                relevance_score=s.get("relevance_score", 0.0),
                snippet=s.get("snippet"),
                symbol_name=s.get("symbol_name"),
                commit_sha=s.get("commit_sha"),
                verified=s.get("verified", True),
                evidence_type=s.get("evidence_type", "verified_span"),
            ))

    return QuestionResponse(
        question_id=q.id,
        repository_id=q.repository_id,
        question=q.question_text,
        answer=q.answer_text,
        confidence_score=q.confidence_score,
        commit_sha=commit_sha,
        sources=sources,
        model_used=q.model_used,
        processing_time_ms=q.processing_time_ms,
        created_at=q.created_at,
    )


def _local_to_response(
    item: dict, fallback_commit_sha: str | None = None
) -> QuestionResponse:
    """Map a LocalWorkspaceStore question dict to QuestionResponse."""
    commit_sha = item.get("commit_sha") or fallback_commit_sha
    if commit_sha is None:
        for source in item.get("sources") or []:
            if source.get("commit_sha"):
                commit_sha = source["commit_sha"]
                break
    return QuestionResponse.model_validate({**item, "commit_sha": commit_sha})


# ─── POST /repositories/{repo_id}/questions ─────────────

@router.post(
    "/repositories/{repo_id}/questions",
    response_model=QuestionResponse,
    summary="Ask a question about a repository",
)
async def ask_question(
    repo_id: int,
    payload: QuestionCreate,
    db: AsyncSession = Depends(get_db),
) -> QuestionResponse:
    store = get_local_store()
    if store is not None:
        repo = await run_in_threadpool(store.get_repository, repo_id)
        if not repo:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "Repository not found", "repository_id": repo_id},
            )
        if repo.get("status") != "ready":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "Repository not ready for questions",
                    "status": repo.get("status"),
                    "message": "Please wait for analysis to complete",
                },
            )
        qa_result = await run_in_threadpool(
            store.answer_question, repo_id, payload.question
        )
        return _local_to_response(qa_result, fallback_commit_sha=repo.get("commit_sha"))

    # Verify repository exists and is ready
    result = await db.execute(
        select(Repository).where(Repository.id == repo_id)
    )
    repo = result.scalar_one_or_none()

    if not repo:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Repository not found", "repository_id": repo_id},
        )

    if repo.status != "ready":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "Repository not ready for questions",
                "status": repo.status,
                "message": "Please wait for analysis to complete",
            },
        )

    from app.services.qa_engine import QAEngine
    
    qa_engine = QAEngine(db)
    qa_result = await qa_engine.answer(repo_id, payload.question)

    if not qa_result.get("answer"):
        qa_result["answer"] = "No answer could be synthesized from the codebase context."

    new_question = Question(
        repository_id=repo_id,
        question_text=payload.question,
        answer_text=qa_result["answer"],
        confidence_score=qa_result["confidence_score"],
        sources=qa_result["sources"],
        model_used=qa_result["model_used"],
        processing_time_ms=qa_result["processing_time_ms"],
    )
    db.add(new_question)
    await db.commit()
    await db.refresh(new_question)

    return _to_response(new_question)


# ─── GET /repositories/{repo_id}/questions ───────────────

@router.get(
    "/repositories/{repo_id}/questions",
    response_model=QuestionListResponse,
    summary="List question history for a repository",
)
async def list_questions(
    repo_id: int,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> QuestionListResponse:
    store = get_local_store()
    if store is not None:
        data = await run_in_threadpool(store.list_questions, repo_id, limit, offset)
        return QuestionListResponse(
            total=data["total"],
            limit=data["limit"],
            offset=data["offset"],
            questions=[_local_to_response(q) for q in data["questions"]],
        )

    base = select(Question).where(Question.repository_id == repo_id)

    total = (
        await db.execute(
            select(sa_func.count()).select_from(base.subquery())
        )
    ).scalar() or 0

    result = await db.execute(
        base.order_by(Question.created_at.desc()).offset(offset).limit(limit)
    )
    questions = result.scalars().all()

    return QuestionListResponse(
        total=total,
        limit=limit,
        offset=offset,
        questions=[_to_response(q) for q in questions],
    )


# ─── GET /questions/{question_id} ────────────────────────

@router.get(
    "/questions/{question_id}",
    response_model=QuestionResponse,
    summary="Get a single question with full answer",
)
async def get_question(
    question_id: int,
    db: AsyncSession = Depends(get_db),
) -> QuestionResponse:
    store = get_local_store()
    if store is not None:
        question = await run_in_threadpool(store.get_question, question_id)
        if not question:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "Question not found", "question_id": question_id},
            )
        return _local_to_response(question)

    result = await db.execute(
        select(Question).where(Question.id == question_id)
    )
    question = result.scalar_one_or_none()

    if not question:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Question not found", "question_id": question_id},
        )

    return _to_response(question)


# ─── DELETE /questions/{question_id} ─────────────────────

@router.delete(
    "/questions/{question_id}",
    response_model=QuestionDeleteResponse,
    summary="Delete a question",
)
async def delete_question(
    question_id: int,
    db: AsyncSession = Depends(get_db),
) -> QuestionDeleteResponse:
    store = get_local_store()
    if store is not None:
        deleted = await run_in_threadpool(store.delete_question, question_id)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "Question not found", "question_id": question_id},
            )
        return QuestionDeleteResponse.model_validate(deleted)

    result = await db.execute(
        select(Question).where(Question.id == question_id)
    )
    question = result.scalar_one_or_none()

    if not question:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "Question not found", "question_id": question_id},
        )

    await db.delete(question)

    return QuestionDeleteResponse(
        message="Question deleted successfully",
        question_id=question_id,
    )
