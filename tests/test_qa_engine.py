"""
Tests for QA Engine.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.models.repository import Repository
from app.models.source_file import SourceFile
from app.services.qa_engine import QAEngine

SOURCE = "import os\n\n\ndef load():\n    return os.environ\n"
CHUNK = {
    "id": 1,
    "file_path": "app/settings.py",
    "chunk_text": "def load():\n    return os.environ",
    "chunk_type": "function",
    "line_start": 4,
    "line_end": 5,
    "language": "python",
    "symbol_name": "load",
    "similarity": 0.87654,
}


@pytest.fixture
async def session(tmp_path):
    """A database holding one repository with one stored source file."""
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'qa.db').as_posix()}", poolclass=NullPool
    )
    async with engine.begin() as connection:
        for model in (Repository, SourceFile):
            await connection.run_sync(model.__table__.create)
    async with AsyncSession(engine) as db:
        db.add(Repository(id=1, name="demo", repo_url="https://github.com/o/demo",
                          branch="main", status="ready", commit_sha="a" * 40))
        await db.flush()
        db.add(SourceFile(repository_id=1, file_path="app/settings.py", content=SOURCE,
                          sha256="0" * 64, line_count=5, language="python"))
        await db.commit()
        yield db
    await engine.dispose()


async def ask(db, chunks, generated=("Grounded answer.", "test-model")):
    """Answer a question with retrieval and generation replaced."""
    with patch("app.services.qa_engine.EmbeddingService.generate_embedding",
               return_value=[0.1, 0.2]), \
         patch.object(QAEngine, "_retrieve_chunks", AsyncMock(return_value=chunks)), \
         patch.object(QAEngine, "_generate_answer", AsyncMock(return_value=generated)) as generate:
        return await QAEngine(db).answer(1, "How are settings loaded?"), generate


def test_qa_engine_build_prompt():
    """Test that the prompt is built correctly."""
    context = "def my_func(): return True"
    question = "What does this function do?"

    prompt = QAEngine._build_prompt(question, context)

    assert "You are an expert code analyst" in prompt
    assert context in prompt
    assert question in prompt


async def test_answer_cites_verified_spans(session):
    result, generate = await ask(session, [CHUNK])

    assert result["answer"] == "Grounded answer."
    assert result["model_used"] == "test-model"
    assert result["confidence_score"] == 0.877
    assert result["error"] is False
    assert result["sources"] == [{
        "file": "app/settings.py",
        "line_start": 4,
        "line_end": 5,
        "relevance_score": 0.877,
        "snippet": "def load():\n    return os.environ",
        "symbol_name": "load",
        "commit_sha": "a" * 40,
        "verified": True,
        "evidence_type": "verified_span",
    }]
    prompt = generate.await_args.args[0]
    assert "app/settings.py (lines 4-5)" in prompt
    assert "How are settings loaded?" in prompt


@pytest.mark.parametrize("change", [
    {"line_end": 99},  # beyond the stored file
    {"file_path": "app/legacy.py"},  # indexed before snapshots were stored
    {"line_start": None, "line_end": None},
])
async def test_uncheckable_spans_are_reported_as_candidates(session, change):
    result, _ = await ask(session, [{**CHUNK, **change}])

    source = result["sources"][0]
    assert source["verified"] is False
    assert source["evidence_type"] == "retrieval_candidate"
    assert source["snippet"] == CHUNK["chunk_text"]


async def test_no_retrieved_chunks_skips_the_model():
    result, generate = await ask(AsyncMock(), [])

    assert "couldn't find relevant code" in result["answer"]
    assert (result["sources"], result["confidence_score"]) == ([], 0.0)
    generate.assert_not_awaited()


async def test_retrieval_is_scoped_and_normalises_paths():
    db = AsyncMock()
    db.execute.return_value = MagicMock(fetchall=lambda: [
        SimpleNamespace(**{**CHUNK, "file_path": "app\\settings.py"})
    ])

    chunks = await QAEngine(db)._retrieve_chunks(7, [0.5, 0.25], top_k=3)

    assert chunks[0]["file_path"] == "app/settings.py"
    assert chunks[0]["symbol_name"] == "load"
    assert db.execute.await_args.args[1] == {
        "repo_id": 7, "embedding": "[0.5,0.25]", "top_k": 3,
    }
