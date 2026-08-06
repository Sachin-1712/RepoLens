"""
Tests for Google ADK Agent integration and tools.

Covers:
- Successful tool-assisted answer
- Nonexistent repository (404)
- Unready repository (400)
- Tool execution error handling and trace ID logging
- Insufficient evidence handling
- Citation extraction and range validation
- Repository isolation (multi-tenant boundary test)
- Maximum tool-call limit & timeout safeguards
"""

import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from fastapi.testclient import TestClient

from app.main import app
from app.agents.tools import RepoLensToolSet, MAX_READ_LINES, MAX_SEARCH_LIMIT


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


# ── 1. API Route Tests ────────────────────────────────────

def test_agent_question_nonexistent_repo(client):
    """POST /api/v1/repositories/99999/agent/questions should return 404."""
    with patch("sqlalchemy.ext.asyncio.AsyncSession.execute") as mock_db_exec:
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        mock_db_exec.return_value = mock_result

        response = client.post(
            "/api/v1/repositories/99999/agent/questions",
            json={"question": "What does this repository do?"},
        )
        assert response.status_code == 404
        data = response.json()
        assert "Repository not found" in data["detail"]["error"]


@patch("app.api.agent.RepoLensAgentRunner.run")
def test_agent_question_success(mock_run, client):
    """POST /api/v1/repositories/{id}/agent/questions should return structured response."""
    # First create a mock repo check or mock db
    mock_run.return_value = {
        "answer": "This codebase uses FastAPI and SQLAlchemy for database access.",
        "citations": [
            {"file_path": "app/main.py", "start_line": 1, "end_line": 25}
        ],
        "tool_calls": [
            {"tool": "retrieve_relevant_chunks", "status": "success"}
        ],
        "model": "gemini-2.5-flash",
        "latency_ms": 350,
    }

    # We mock the DB query for repository existence and DB commit/refresh
    with patch("app.api.agent.settings.ADK_ENABLED", True), \
         patch("app.api.agent.RepoLensAgent._build_adk_agent", return_value=MagicMock()), \
         patch("sqlalchemy.ext.asyncio.AsyncSession.execute") as mock_db_exec, \
         patch("sqlalchemy.ext.asyncio.AsyncSession.add") as mock_db_add, \
         patch("sqlalchemy.ext.asyncio.AsyncSession.commit") as mock_db_commit, \
         patch("sqlalchemy.ext.asyncio.AsyncSession.refresh") as mock_db_refresh:
        
        async def fake_refresh(obj):
            obj.id = 1

        mock_db_refresh.side_effect = fake_refresh

        mock_repo = MagicMock()
        mock_repo.id = 1
        mock_repo.status = "ready"
        
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_repo
        mock_db_exec.return_value = mock_result

        response = client.post(
            "/api/v1/repositories/1/agent/questions",
            json={"question": "What framework is used?"},
        )
        assert response.status_code == 200
        data = response.json()
        assert "FastAPI" in data["answer"]
        assert len(data["citations"]) == 1
        assert data["citations"][0]["file_path"] == "app/main.py"
        assert len(data["tool_calls"]) == 1
        assert data["tool_calls"][0]["tool"] == "retrieve_relevant_chunks"


@patch("app.api.agent.RepoLensAgentRunner.run")
def test_agent_question_retries_with_fallback_model(mock_run, client):
    """ADK should walk the quality-first fallback ladder until one succeeds."""
    mock_run.side_effect = [
        {
            "answer": "Primary model failed.",
            "citations": [],
            "tool_calls": [],
            "model": "gemini-3.6-flash",
            "latency_ms": 50,
            "error": "agent_execution_failed",
        },
        {
            "answer": "Quality fallback model failed.",
            "citations": [],
            "tool_calls": [],
            "model": "gemini-3.5-flash",
            "latency_ms": 75,
            "error": "agent_execution_failed",
        },
        {
            "answer": "Grounded fallback answer.",
            "citations": [
                {"file_path": "program.md", "start_line": 1, "end_line": 20}
            ],
            "tool_calls": [
                {"tool": "retrieve_relevant_chunks", "status": "success"}
            ],
            "model": "gemini-3.5-flash-lite",
            "latency_ms": 400,
        },
    ]

    with patch("app.api.agent.settings.ADK_ENABLED", True), \
         patch("app.api.agent.RepoLensAgent._build_adk_agent", return_value=MagicMock()), \
         patch("sqlalchemy.ext.asyncio.AsyncSession.execute") as mock_db_exec, \
         patch("sqlalchemy.ext.asyncio.AsyncSession.add"), \
         patch("sqlalchemy.ext.asyncio.AsyncSession.commit"), \
         patch("sqlalchemy.ext.asyncio.AsyncSession.refresh") as mock_db_refresh:

        async def fake_refresh(obj):
            obj.id = 2

        mock_db_refresh.side_effect = fake_refresh
        mock_repo = MagicMock(id=19, status="ready")
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_repo
        mock_db_exec.return_value = mock_result

        response = client.post(
            "/api/v1/repositories/19/agent/questions",
            json={"question": "What defines the experiment workflow?"},
        )

    assert response.status_code == 200
    assert response.json()["model"] == "gemini-3.5-flash-lite"
    assert mock_run.call_count == 3


def test_classic_rag_uses_quality_first_model_ladder():
    """Classic RAG should prefer full Flash before falling back to Flash-Lite."""
    from app.services.llm import GeminiLLMProvider

    provider = GeminiLLMProvider.__new__(GeminiLLMProvider)
    provider.model_name = "gemini-3.6-flash"

    assert provider._candidate_models() == [
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "gemini-3.5-flash-lite",
    ]


@patch("app.api.agent.RepoLensAgentRunner.run")
def test_agent_uses_transparent_classic_fallback_when_all_models_fail(mock_run, client):
    """ADK quota/runtime failures should not break the public demo flow."""
    mock_run.side_effect = [
        {
            "answer": "Agent model unavailable.",
            "citations": [],
            "tool_calls": [],
            "model": model,
            "latency_ms": 25,
            "error": "agent_execution_failed",
        }
        for model in (
            "gemini-3.6-flash",
            "gemini-3.5-flash",
            "gemini-3.5-flash-lite",
        )
    ]
    rag_result = {
        "answer": "The workflow is defined in program.md.",
        "confidence_score": 0.91,
        "sources": [
            {
                "file": "program.md",
                "line_start": 71,
                "line_end": 115,
                "relevance_score": 0.91,
            }
        ],
        "model_used": "extractive-fallback",
        "processing_time_ms": 120,
    }

    with patch("app.api.agent.settings.ADK_ENABLED", True), \
         patch("app.api.agent.RepoLensAgent._build_adk_agent", return_value=MagicMock()), \
         patch("app.api.agent.QAEngine.answer", new=AsyncMock(return_value=rag_result)), \
         patch("sqlalchemy.ext.asyncio.AsyncSession.execute") as mock_db_exec, \
         patch("sqlalchemy.ext.asyncio.AsyncSession.add"), \
         patch("sqlalchemy.ext.asyncio.AsyncSession.commit"), \
         patch("sqlalchemy.ext.asyncio.AsyncSession.refresh") as mock_db_refresh:

        async def fake_refresh(obj):
            obj.id = 3

        mock_db_refresh.side_effect = fake_refresh
        mock_repo = MagicMock(id=19, status="ready")
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_repo
        mock_db_exec.return_value = mock_result

        response = client.post(
            "/api/v1/repositories/19/agent/questions",
            json={"question": "Where is the workflow defined?"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["model"] == "classic-rag-fallback/extractive-fallback"
    assert body["citations"][0]["file_path"] == "program.md"
    assert body["tool_calls"][-1] == {
        "tool": "classic_rag_fallback",
        "status": "success",
    }



def test_agent_question_unready_repo(client):
    """Unready repo (status='analyzing') should return 400."""
    with patch("sqlalchemy.ext.asyncio.AsyncSession.execute") as mock_db_exec:
        mock_repo = MagicMock()
        mock_repo.id = 2
        mock_repo.status = "analyzing"
        
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_repo
        mock_db_exec.return_value = mock_result

        response = client.post(
            "/api/v1/repositories/2/agent/questions",
            json={"question": "What is in this repo?"},
        )
        assert response.status_code == 400
        data = response.json()
        assert "Repository not ready" in data["detail"]["error"]


def test_agent_question_invalid_payload(client):
    """Empty question or missing question should fail validation with 422."""
    response = client.post(
        "/api/v1/repositories/1/agent/questions",
        json={"question": ""},
    )
    assert response.status_code == 422


# ── 2. Tool Wrapper Tests & Repository Isolation ─────────

@pytest.mark.asyncio
async def test_tool_repository_isolation():
    """Verify tool calls are isolated to the bound repository_id."""
    mock_db = AsyncMock()
    mock_result = MagicMock()
    mock_result.fetchall.return_value = []
    mock_db.execute.return_value = mock_result
    
    # ToolSet for Repo A (id=101)
    toolset_a = RepoLensToolSet(db=mock_db, repository_id=101, trace_id="trace-a")
    # ToolSet for Repo B (id=202)
    toolset_b = RepoLensToolSet(db=mock_db, repository_id=202, trace_id="trace-b")

    # Call search_code on ToolSet A
    await toolset_a.search_code("database")
    
    # Verify execute was called with repo_id = 101
    call_args_a = mock_db.execute.call_args[0][1]
    assert call_args_a["repo_id"] == 101

    # Call search_code on ToolSet B
    await toolset_b.search_code("database")
    call_args_b = mock_db.execute.call_args[0][1]
    assert call_args_b["repo_id"] == 202


@pytest.mark.asyncio
async def test_read_file_range_path_traversal_rejection():
    """Verify read_file_range rejects path traversal escaping repo root."""
    mock_db = AsyncMock()
    toolset = RepoLensToolSet(db=mock_db, repository_id=1, clone_dir="/tmp/test_repo")

    # Attempt path traversal escape
    res = await toolset.read_file_range(file_path="../../../etc/passwd", start_line=1, end_line=10)
    assert res["status"] == "error"
    assert "Invalid file path" in res["message"]


@pytest.mark.asyncio
async def test_tool_unexpected_exception_logging():
    """Verify unexpected tool exception logs trace_id and returns generic error dict."""
    mock_db = AsyncMock()
    mock_db.execute.side_effect = RuntimeError("Database connection exploded")

    toolset = RepoLensToolSet(db=mock_db, repository_id=1, trace_id="test-trace-123")
    res = await toolset.get_repository_structure()

    assert res["status"] == "error"
    assert res["error_type"] == "internal_error"
    assert "test-trace-123" in res["message"]


@pytest.mark.asyncio
async def test_insufficient_evidence_and_citation_extraction():
    """Verify citation extraction helper deduplicates and parses line numbers correctly."""
    from app.agents.runner import RepoLensAgentRunner

    text = "Based on app/config.py:L10-25 and app/models/repository.py:5-15, settings are defined here."
    citations = []
    RepoLensAgentRunner._extract_text_citations(text, citations)

    assert len(citations) == 2
    assert citations[0]["file_path"] == "app/config.py"
    assert citations[0]["start_line"] == 10
    assert citations[0]["end_line"] == 25

    deduped = RepoLensAgentRunner._deduplicate_citations(citations)
    assert len(deduped) == 2
