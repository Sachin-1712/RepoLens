"""
Agent API Endpoint – Experimental Google ADK Agent Question Answering.

POST /api/v1/repositories/{repository_id}/agent/questions
"""

import logging
import uuid
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.config import settings
from app.models.repository import Repository
from app.models.question import Question
from app.agents.tools import RepoLensToolSet
from app.agents.repolens_agent import RepoLensAgent
from app.agents.runner import RepoLensAgentRunner
from app.services.qa_engine import QAEngine

router = APIRouter(tags=["ADK Agent"])
logger = logging.getLogger(__name__)


# ── Request / Response Schemas ────────────────────────────

class AgentQuestionCreate(BaseModel):
    """Request payload for agent question answering."""
    question: str = Field(
        ...,
        min_length=1,
        max_length=1000,
        description="The question to ask the RepoLens ADK code agent.",
        examples=["What authentication methods are used in this codebase?"],
    )


class Citation(BaseModel):
    """Citation specifying file path and line range."""
    file_path: str = Field(..., examples=["app/main.py"])
    start_line: int = Field(..., examples=[1])
    end_line: int = Field(..., examples=[20])


class ToolCallRecord(BaseModel):
    """Audit record of a tool execution during investigation."""
    tool: str = Field(..., examples=["retrieve_relevant_chunks"])
    status: str = Field(..., examples=["success"])


class AgentQuestionResponse(BaseModel):
    """Response payload for agent question answering."""
    question_id: int
    answer: str
    citations: List[Citation]
    tool_calls: List[ToolCallRecord]
    model: str
    latency_ms: int


# ── POST /repositories/{repo_id}/agent/questions ─────────

@router.post(
    "/repositories/{repo_id}/agent/questions",
    response_model=AgentQuestionResponse,
    status_code=status.HTTP_200_OK,
    summary="Ask a question about a repository using Google ADK Agent",
)
async def ask_agent_question(
    repo_id: int,
    payload: AgentQuestionCreate,
    db: AsyncSession = Depends(get_db),
) -> AgentQuestionResponse:
    """
    Experimental ADK Agent endpoint.
    Actively investigates code using repository-bound tools before generating an answer.
    """
    trace_id = str(uuid.uuid4())
    logger.info("Agent question received [repo_id=%s, trace_id=%s]: %s", repo_id, trace_id, payload.question[:80])

    # 1. Validate repository existence and readiness status
    result = await db.execute(select(Repository).where(Repository.id == repo_id))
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
                "message": "Please wait for repository analysis to complete",
            },
        )

    if not settings.ADK_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error": "ADK Agent mode is not enabled",
                "message": (
                    "Classic RAG remains available. Enable ADK only after "
                    "installing its runtime and configuring a billed Gemini or Vertex project."
                ),
            },
        )

    # 2. Instantiate repository-bound toolset (repository_id is NOT an LLM argument)
    tool_set = RepoLensToolSet(
        db=db,
        repository_id=repo_id,
        trace_id=trace_id,
    )

    # 3. Execute the investigation with the same provider fallback policy as
    # Classic RAG. Model access differs between Gemini API keys, so a public
    # deployment must not advertise ADK as available and then fail solely
    # because the preferred model is unavailable to that key.
    model_candidates = [
        settings.GEMINI_MODEL,
        "gemini-3.5-flash",
        settings.ADK_FALLBACK_MODEL,
    ]
    agent_output = None
    runtime_available = False
    for model_name in dict.fromkeys(model_candidates):
        if not model_name:
            continue
        agent = RepoLensAgent(tools=tool_set.get_tools(), model_name=model_name)
        if agent.agent_instance is None:
            continue
        runtime_available = True
        runner = RepoLensAgentRunner(agent=agent, tool_set=tool_set)
        agent_output = await runner.run(question=payload.question)
        if not agent_output.get("error"):
            break
        logger.warning(
            "ADK model failed [model=%s, reason=%s, trace_id=%s]; trying fallback",
            model_name,
            agent_output["error"],
            trace_id,
        )

    if not runtime_available:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error": "Google ADK runtime is unavailable",
                "message": "Install the pinned optional ADK dependencies before enabling this mode.",
            },
        )

    # 4. Validate the final investigation result. Public demo traffic can
    # exhaust or temporarily lose access to every free-tier ADK model. Keep the
    # endpoint useful and honest by falling back to the same cited Classic RAG
    # pipeline, with an explicit model label and tool-call record.
    assert agent_output is not None
    if agent_output.get("error"):
        logger.warning(
            "All ADK models failed [reason=%s, trace_id=%s]; using Classic RAG fallback",
            agent_output["error"],
            trace_id,
        )
        rag_result = await QAEngine(db).answer(repo_id, payload.question)
        if not rag_result.get("answer"):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": "ADK Agent and Classic RAG fallback were unavailable",
                    "reason": agent_output["error"],
                },
            )

        prior_tool_calls = agent_output.get("tool_calls", [])
        agent_output = {
            "answer": rag_result["answer"],
            "citations": [
                {
                    "file_path": source["file"],
                    "start_line": source["line_start"],
                    "end_line": source["line_end"],
                }
                for source in rag_result.get("sources", [])
            ],
            "tool_calls": [
                *prior_tool_calls,
                {"tool": "classic_rag_fallback", "status": "success"},
            ],
            "model": f"classic-rag-fallback/{rag_result['model_used']}",
            "latency_ms": (
                agent_output.get("latency_ms", 0)
                + rag_result.get("processing_time_ms", 0)
            ),
        }

    citations = [Citation(**c) for c in agent_output["citations"]]
    tool_calls = [ToolCallRecord(**t) for t in agent_output["tool_calls"]]

    # 5. Save the question to the database
    new_question = Question(
        repository_id=repo_id,
        question_text=payload.question,
        answer_text=agent_output["answer"],
        confidence_score=None,
        sources=[
            {
                "file": citation["file_path"],
                "line_start": citation["start_line"],
                "line_end": citation["end_line"],
                "relevance_score": 1.0,
            }
            for citation in agent_output["citations"]
        ],
        model_used=agent_output["model"],
        processing_time_ms=agent_output["latency_ms"],
    )
    db.add(new_question)
    await db.commit()
    await db.refresh(new_question)

    return AgentQuestionResponse(
        question_id=new_question.id,
        answer=agent_output["answer"],
        citations=citations,
        tool_calls=tool_calls,
        model=agent_output["model"],
        latency_ms=agent_output["latency_ms"],
    )
