"""
Tests for the chunking, ingestion scope, analysis task and agent evidence services.
"""

import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import git
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.agents.runner import RepoLensAgentRunner
from app.agents.tools import MAX_READ_LINES, RepoLensToolSet
from app.config import settings
from app.models.analysis_job import AnalysisJob
from app.models.code_chunk import CodeChunk
from app.models.repository import Repository
from app.models.source_file import SourceFile
from app.services.chunking import ChunkingService
from app.services.ingestion import IngestionService


def chunk(content, path="pkg/mod.py"):
    return ChunkingService.chunk_content(path, content, ChunkingService.detect_language(path))


def by_symbol(chunks):
    return {item.symbol_name: item for item in chunks if item.symbol_name}


# ── Chunking ─────────────────────────────────────────────

def test_extract_python_chunks():
    """Python files should be chunked by function/class."""
    code = '''
def hello():
    """Say hello."""
    return "hello"

class MyClass:
    """A test class."""
    
    def method(self):
        return 42
'''
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        py_file = root / "example.py"
        py_file.write_text(code)

        chunks = ChunkingService.chunk_file(py_file, root)

    # Should find: hello function, MyClass class, method function
    assert [(c.symbol_name, c.chunk_type, c.line_start, c.line_end) for c in chunks] == [
        ("hello", "function", 2, 4),
        ("MyClass", "class", 6, 10),
        ("MyClass.method", "function", 9, 10),
    ]
    assert chunks[0].docstring == "Say hello."
    assert chunks[2].parent_symbol == "MyClass"


def test_extract_generic_chunks():
    """Non-Python files should be chunked by line blocks."""
    code = "\n".join(f"line {i}" for i in range(100))

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        js_file = root / "script.js"
        js_file.write_text(code)

        chunks = ChunkingService.chunk_file(js_file, root)

    assert [(c.line_start, c.line_end) for c in chunks] == [(1, 50), (51, 100)]
    assert all(c.chunk_type == "block" for c in chunks)
    assert all(c.language == "javascript" for c in chunks)


def test_empty_file_produces_no_chunks():
    """Empty files should produce zero chunks."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        empty = root / "empty.py"
        empty.write_text("")

        chunks = ChunkingService.chunk_file(empty, root)

    assert chunks == []


def test_chunk_text_is_the_exact_source_range():
    """Indentation, decorators and module-level code all survive chunking."""
    code = (
        "import os\n\nLIMIT = 3\n\n\n"
        "class Box:\n    @property\n    def size(self):\n        return LIMIT\n\n\n"
        "if os.name:\n    print(LIMIT)\n"
    )
    chunks = chunk(code)
    lines = code.splitlines()
    for item in chunks:
        assert item.chunk_text == "\n".join(lines[item.line_start - 1:item.line_end])

    size = by_symbol(chunks)["Box.size"]
    assert (size.line_start, size.line_end) == (7, 9)
    assert size.chunk_text.startswith("    @property")
    blocks = [(c.line_start, c.line_end) for c in chunks if c.chunk_type == "block"]
    assert blocks == [(1, 3), (12, 13)]


def test_every_non_blank_line_is_covered():
    code = Path(__file__).read_text(encoding="utf-8")
    covered = {
        number for item in chunk(code) for number in range(item.line_start, item.line_end + 1)
    }
    assert not [
        number for number, line in enumerate(code.splitlines(), 1)
        if line.strip() and number not in covered
    ]


def test_signatures_are_complete_when_wrapped():
    symbols = by_symbol(chunk(
        "class Job(Base, metaclass=Meta):\n"
        "    async def run(\n        self,\n        *,\n        retries: int = 3,\n"
        "    ) -> None:\n        pass\n"
    ))
    assert symbols["Job"].signature == "class Job(Base, metaclass=Meta):"
    assert symbols["Job.run"].signature == "async def run(self, *, retries: int=3) -> None:"


def test_form_feeds_do_not_shift_line_numbers():
    """Python and Git do not count a form feed as a line break."""
    function = by_symbol(chunk("import os\n\x0c\ndef after():\n    return 1\n"))["after"]
    assert (function.line_start, function.line_end) == (3, 4)
    assert function.chunk_text == "def after():\n    return 1"


def test_windows_paths_and_invalid_python():
    chunks = chunk("def broken(:\n    pass\n", path="pkg\\sub\\bad.py")
    assert [(c.file_path, c.chunk_type) for c in chunks] == [("pkg/sub/bad.py", "block")]


# ── Ingestion scope ──────────────────────────────────────

def test_discovery_counts_skipped_files(tmp_path, monkeypatch):
    (tmp_path / "main.py").write_text("x = 1\n")
    (tmp_path / "logo.png").write_bytes(b"png")
    (tmp_path / "huge.py").write_text("x" * 100)
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "dep.js").write_text("1")
    monkeypatch.setattr(settings, "MAX_FILE_BYTES", 50)

    files, skipped = IngestionService.discover_with_scope(str(tmp_path))

    assert [path.name for path in files] == ["main.py"]
    assert skipped == 2


def commit_all(repository, message="change"):
    repository.git.add(A=True)
    author = git.Actor("Test", "test@example.com")
    return repository.index.commit(message, author=author, committer=author).hexsha


def test_head_commit_sha(tmp_path):
    assert IngestionService.get_head_commit_sha(str(tmp_path)) is None
    with git.Repo.init(tmp_path) as repository:
        assert IngestionService.get_head_commit_sha(str(tmp_path)) is None
        (tmp_path / "a.py").write_text("x = 1\n")
        sha = commit_all(repository)
    assert IngestionService.get_head_commit_sha(str(tmp_path)) == sha


# ── Analysis task ────────────────────────────────────────

@pytest.fixture
def analysis(tmp_path, monkeypatch):
    """Run the analysis task on SQLite against a local checkout."""
    from app.services.embedding import EmbeddingService
    from app.tasks import analysis as module

    checkout = tmp_path / "checkout"
    checkout.mkdir()
    engine = create_engine(f"sqlite:///{(tmp_path / 'task.db').as_posix()}")
    for model in (Repository, SourceFile, CodeChunk, AnalysisJob):
        model.__table__.create(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as db:
        db.add(Repository(id=1, name="demo", repo_url="https://github.com/o/demo", branch="main"))
        db.flush()
        db.add(CodeChunk(repository_id=1, file_path="legacy.py", chunk_text="old",
                         line_start=1, line_end=1))
        db.commit()

    embedded = []

    def embed(texts):
        embedded.append(list(texts))
        return [[0.0] * settings.EMBEDDING_DIMENSION for _ in texts]

    monkeypatch.setattr(module, "SyncSessionLocal", Session)
    monkeypatch.setattr(EmbeddingService, "generate_embeddings_batch", embed)
    monkeypatch.setattr(IngestionService, "clone_repository", lambda *args: str(checkout))
    monkeypatch.setattr(IngestionService, "cleanup", lambda *args: None)
    yield SimpleNamespace(
        run=lambda: module.analyze_repository_task.run(1),
        checkout=checkout, Session=Session, embedded=embedded,
    )
    engine.dispose()


def test_analysis_stores_snapshot_and_only_reindexes_changes(analysis):
    root = analysis.checkout
    (root / "keep.py").write_text('def keep():\n    """Stay."""\n')
    (root / "edit.py").write_text("def edit():\n    return 1\n")
    (root / "drop.py").write_text("def drop():\n    return 1\n")
    (root / "logo.png").write_bytes(b"png")
    with git.Repo.init(root) as repository:
        first = commit_all(repository)
        analysis.run()

        with analysis.Session() as db:
            repo = db.get(Repository, 1)
            assert (repo.status, repo.commit_sha, repo.total_files) == ("ready", first, 3)
            assert repo.indexed_scope["skipped_files"] == 1
            assert repo.languages["python"]["files"] == 3
            chunks = {item.file_path: item for item in db.query(CodeChunk)}
            assert chunks.keys() == {"keep.py", "edit.py", "drop.py"}  # legacy chunk replaced
            assert (chunks["keep.py"].symbol_name, chunks["keep.py"].docstring) == ("keep", "Stay.")
            kept_id = chunks["keep.py"].id

        (root / "edit.py").write_text("def edit():\n    return 2\n")
        (root / "drop.py").unlink()
        second = commit_all(repository)
        analysis.run()

    assert analysis.embedded[1] == ["def edit():\n    return 2"]
    with analysis.Session() as db:
        assert db.get(Repository, 1).commit_sha == second
        assert {row.file_path: row.content for row in db.query(SourceFile)} == {
            "keep.py": 'def keep():\n    """Stay."""\n',
            "edit.py": "def edit():\n    return 2\n",
        }
        chunks = {item.file_path: item for item in db.query(CodeChunk)}
        assert chunks.keys() == {"keep.py", "edit.py"}
        assert chunks["keep.py"].id == kept_id


# ── Agent file reads ─────────────────────────────────────

def toolset(*results, **kwargs):
    """Build a toolset whose successive queries return the given rows."""
    db = AsyncMock()
    db.execute.side_effect = [
        MagicMock(fetchall=MagicMock(return_value=rows)) for rows in results
    ]
    return RepoLensToolSet(db=db, repository_id=1, **kwargs)


@pytest.fixture(autouse=True)
def no_local_store(monkeypatch):
    monkeypatch.setattr("app.agents.tools.get_local_store", lambda: None)


def source_row(path, content):
    return SimpleNamespace(file_path=path, content=content)


def chunk_row(path, text, start):
    return SimpleNamespace(file_path=path, chunk_text=text, line_start=start, line_end=start)


async def test_read_file_range_prefers_the_stored_snapshot():
    content = "\n".join(f"line {number}" for number in range(1, 501))
    result = await toolset([source_row("app/main.py", content)]).read_file_range(
        "app\\main.py", 10, 400
    )
    assert (result["start_line"], result["end_line"]) == (10, 9 + MAX_READ_LINES)
    assert result["content"].startswith("line 10\n")
    assert (result["file_path"], result["total_lines"], result["verified"]) == (
        "app/main.py", 500, True
    )


async def test_read_file_range_resolves_only_unambiguous_partial_paths():
    rows = [source_row("a/util.py", "a"), source_row("b/util.py", "b")]
    assert (await toolset(rows[:1]).read_file_range("util.py"))["file_path"] == "a/util.py"
    result = await toolset(rows, []).read_file_range("util.py")
    assert result["status"] == "error"


async def test_read_file_range_places_chunks_at_their_recorded_lines():
    rows = [chunk_row("a.py", "class A:\n    def f(self):\n        pass", 3),
            chunk_row("a.py", "    def f(self):\n        pass", 4)]
    result = await toolset([], rows).read_file_range("a.py", 4, 5)
    assert result["content"] == "    def f(self):\n        pass"
    assert result["verified"] is False


async def test_read_file_range_uses_the_local_store(monkeypatch):
    store = MagicMock()
    store.get_source_files.return_value = [{"file_path": "a.py", "content": "x = 1\n"}]
    monkeypatch.setattr("app.agents.tools.get_local_store", lambda: store)
    tools = toolset()
    assert (await tools.read_file_range("a.py"))["content"] == "x = 1"
    tools.db.execute.assert_not_awaited()


async def test_shared_clone_directory_is_not_readable(tmp_path, monkeypatch):
    (tmp_path / "other-repo").mkdir()
    (tmp_path / "other-repo" / "secret.py").write_text("TOKEN = 1\n")
    monkeypatch.setattr(settings, "CLONE_DIR", str(tmp_path))
    result = await toolset([], []).read_file_range("other-repo/secret.py")
    assert result["status"] == "error"
    explicit = toolset([], clone_dir=str(tmp_path / "other-repo"))
    assert (await explicit.read_file_range("secret.py"))["content"] == "TOKEN = 1"


# ── Agent citations ──────────────────────────────────────

def cite(path, start, end):
    return {"file_path": path, "start_line": start, "end_line": end}


def test_tool_citations_use_the_range_that_was_read():
    citations = []
    RepoLensAgentRunner._collect_tool_citations(
        {"status": "success", "file_path": "a.py", "start_line": 10, "end_line": 20}, citations
    )
    RepoLensAgentRunner._collect_tool_citations(
        {"matches": [{"file_path": "b.py", "line_start": 3, "line_end": 4}]}, citations
    )
    assert citations == [cite("a.py", 10, 20), cite("b.py", 3, 4)]


def test_deduplication_normalises_paths_and_drops_impossible_ranges():
    assert RepoLensAgentRunner._deduplicate_citations([
        cite("pkg\\a.py", 1, 2), cite("pkg/a.py", 1, 2), cite("a.py", 5, 4),
        cite("a.py", 0, 3), cite("a.py", None, None),
    ]) == [cite("pkg/a.py", 1, 2)]


def test_model_citations_need_tool_evidence():
    evidence = [cite("src/a.py", 10, 30)]
    stated = [cite("a.py", 12, 15), cite("src/a.py", 25, 40), cite("made_up.py", 1, 2)]
    assert RepoLensAgentRunner._supported_citations(stated, evidence) == [cite("src/a.py", 12, 15)]
