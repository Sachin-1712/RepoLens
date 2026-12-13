"""Workspace endpoints, mounted alone and served by a local store or the database."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.api import workspace
from app.config import settings
from app.database import get_db
from app.models.code_chunk import CodeChunk
from app.models.repository import Repository
from app.models.source_file import SourceFile
from app.services.local_store import LocalWorkspaceStore
from app.services.reindexer import compute_file_sha256

HELPERS = '''"""Arithmetic helpers."""


def double(value):
    """Return twice the value."""
    return value * 2
'''
MAIN = '''from pkg.helpers import double


class Runner:
    """Runs things."""

    def run(self):
        return double(21)
'''
SOURCES = {"pkg/__init__.py": "", "pkg/helpers.py": HELPERS, "pkg/main.py": MAIN}


def _client():
    app = FastAPI()
    app.include_router(workspace.router, prefix="/api/v1")
    return TestClient(app)


@pytest.fixture
def local(tmp_path, monkeypatch):
    """A client backed by a local store holding one indexed sample repository."""
    root = tmp_path / "sample"
    for name, content in SOURCES.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8"))
    store = LocalWorkspaceStore(tmp_path / "workspace.db")
    repo_id = store.index_local_repo(root, name="sample")["id"]
    monkeypatch.setattr(workspace, "get_local_store", lambda: store)
    monkeypatch.setattr(settings, "DEMO_READ_ONLY", False)
    with _client() as client:
        yield client, f"/api/v1/repositories/{repo_id}", root


@pytest.fixture
def database(tmp_path, monkeypatch):
    """A client backed by SQLAlchemy with one stored snapshot and one chunk-only repository."""
    path = (tmp_path / "app.db").as_posix()
    engine = create_engine(f"sqlite:///{path}")
    for model in (Repository, SourceFile, CodeChunk):
        model.__table__.create(engine)
    with Session(engine) as session:
        session.add_all([
            Repository(id=1, name="snapshot", repo_url="https://github.com/o/snapshot", branch="main",
                       status="ready", commit_sha="a" * 40, languages={},
                       indexed_scope={"skipped_files": 3}),
            Repository(id=2, name="legacy", repo_url="https://github.com/o/legacy", branch="main",
                       status="ready", languages={}),
            Repository(id=3, name="busy", repo_url="https://github.com/o/busy", branch="main",
                       status="analyzing", languages={}),
        ])
        session.flush()
        session.add_all([
            SourceFile(repository_id=1, file_path=name, content=content, language="python",
                       sha256=compute_file_sha256(content), line_count=len(content.splitlines()))
            for name, content in SOURCES.items()
        ])
        session.add(CodeChunk(repository_id=2, file_path="old.py", chunk_type="function",
                              chunk_text="def old():\n    return 1", line_start=3, line_end=4,
                              language="python"))
        session.commit()
    engine.dispose()
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{path}", poolclass=NullPool)

    async def override():
        async with AsyncSession(async_engine, expire_on_commit=False) as session:
            yield session

    monkeypatch.setattr(workspace, "get_local_store", lambda: None)
    monkeypatch.setattr(settings, "DEMO_READ_ONLY", False)
    client = _client()
    client.app.dependency_overrides[get_db] = override
    with client:
        yield client


def _symbol(symbols, qualified_name):
    return next(symbol for symbol in symbols if symbol["qualified_name"] == qualified_name)


# ── Local store ──────────────────────────────────────────

def test_docs_describe_modules_and_symbols(local):
    client, base, _ = local
    body = client.get(f"{base}/docs").json()
    assert body["repository_name"] == "sample"
    assert body["indexed_scope"]["indexed_files"] == 3
    modules = {module["file_path"]: module for module in body["modules"]}
    assert modules["pkg/helpers.py"]["module_docstring"] == "Arithmetic helpers."
    double = _symbol(modules["pkg/helpers.py"]["symbols"], "double")
    assert (double["line_start"], double["line_end"]) == (4, 6)
    assert double["docstring"] == "Return twice the value."
    assert _symbol(modules["pkg/main.py"]["symbols"], "Runner.run")["parent_symbol"] == "Runner"


def test_architecture_links_importer_to_imported(local):
    client, base, _ = local
    body = client.get(f"{base}/architecture").json()
    assert {"pkg/helpers.py", "pkg/main.py"} <= {node["id"] for node in body["nodes"]}
    edge = next(edge for edge in body["edges"] if edge["source"] == "pkg/main.py")
    assert (edge["target"], edge["line_number"]) == ("pkg/helpers.py", 1)
    assert "double" in edge["statement"]
    assert body["summary"]["node_count"] == len(body["nodes"])
    assert body["summary"]["edge_count"] == len(body["edges"])


def test_files_list_hashes_and_counts(local):
    client, base, _ = local
    body = client.get(f"{base}/files").json()
    files = {entry["file_path"]: entry for entry in body["files"]}
    assert body["total_files"] == 3 and files.keys() == SOURCES.keys()
    assert files["pkg/helpers.py"]["line_count"] == 6
    assert files["pkg/helpers.py"]["symbol_count"] == 1
    assert files["pkg/helpers.py"]["sha256"] == compute_file_sha256(HELPERS)


def test_file_content_returns_exact_lines_and_symbols(local):
    client, base, _ = local
    body = client.get(f"{base}/files/content",
                      params={"path": "pkg/helpers.py", "start_line": 4, "end_line": 6}).json()
    assert body["lines"] == [
        {"line_number": number, "text": text}
        for number, text in enumerate(HELPERS.splitlines()[3:6], 4)
    ]
    assert (body["start_line"], body["end_line"], body["total_lines"]) == (4, 6, 6)
    assert body["verified"] is True
    assert _symbol(body["symbols"], "double")["line_start"] == 4


def test_range_past_end_of_file_is_not_verified(local):
    client, base, _ = local
    body = client.get(f"{base}/files/content",
                      params={"path": "pkg/helpers.py", "start_line": 99}).json()
    assert body["lines"] == [] and body["verified"] is False


@pytest.mark.parametrize("path", [
    "", "   ", "pkg/\x00.py", "../secret.py", "pkg/../../secret.py", "pkg\\..\\..\\secret.py",
    "/etc/passwd", "C:\\Windows\\win.ini", "C:secret.py", "\\\\host\\share\\file",
])
def test_unsafe_paths_are_rejected(local, path):
    client, base, _ = local
    assert client.get(f"{base}/files/content", params={"path": path}).status_code == 400


def test_invalid_ranges_are_rejected(local):
    client, base, _ = local
    for params in ({"start_line": 0}, {"start_line": 5, "end_line": 4}):
        response = client.get(f"{base}/files/content", params={"path": "pkg/main.py", **params})
        assert response.status_code == 400


def test_missing_path_parameter_is_rejected(local):
    client, base, _ = local
    assert client.get(f"{base}/files/content").status_code == 400


def test_missing_file_is_404(local):
    client, base, _ = local
    assert client.get(f"{base}/files/content", params={"path": "pkg/none.py"}).status_code == 404


def test_unknown_repository_is_404(local):
    client, _, _ = local
    for suffix in ("docs", "architecture", "files", "files/content?path=a.py"):
        assert client.get(f"/api/v1/repositories/999/{suffix}").status_code == 404
    assert client.post("/api/v1/repositories/999/sync").status_code == 404


def test_sync_reports_unchanged_then_edited_files(local):
    client, base, root = local
    first = client.post(f"{base}/sync")
    assert first.status_code == 200
    body = first.json()
    assert (body["changed_files"], body["added_files"], body["deleted_files"]) == (0, 0, 0)
    assert body["reindexed"] is False

    (root / "pkg/helpers.py").write_bytes(HELPERS.replace("* 2", "+ value").encode("utf-8"))
    (root / "pkg/extra.py").write_bytes(b"EXTRA = 1\n")
    (root / "pkg/main.py").unlink()
    body = client.post(f"{base}/sync").json()
    assert (body["changed_files"], body["added_files"], body["deleted_files"]) == (1, 1, 1)
    assert body["unchanged_files"] == 1 and body["reindexed"] is True

    lines = client.get(f"{base}/files/content", params={"path": "pkg/helpers.py"}).json()["lines"]
    assert lines[-1]["text"] == "    return value + value"
    assert client.get(f"{base}/files/content", params={"path": "pkg/main.py"}).status_code == 404


def test_forced_sync_reindexes_unchanged_repository(local):
    client, base, _ = local
    assert client.post(f"{base}/sync", params={"force": True}).json()["reindexed"] is True


def test_read_only_demo_blocks_sync(local, monkeypatch):
    client, base, _ = local
    monkeypatch.setattr(settings, "DEMO_READ_ONLY", True)
    assert client.post(f"{base}/sync").status_code == 403
    assert client.get(f"{base}/docs").status_code == 200


# ── Database ─────────────────────────────────────────────

def test_database_snapshot_serves_verified_evidence(database):
    base = "/api/v1/repositories/1"
    docs = database.get(f"{base}/docs").json()
    assert docs["commit_sha"] == "a" * 40
    assert docs["indexed_scope"]["skipped_files"] == 3
    edges = database.get(f"{base}/architecture").json()["edges"]
    assert ("pkg/main.py", "pkg/helpers.py") in {(edge["source"], edge["target"]) for edge in edges}
    assert database.get(f"{base}/files").json()["total_files"] == 3
    body = database.get(f"{base}/files/content",
                        params={"path": "pkg/main.py", "start_line": 7, "end_line": 8}).json()
    assert [line["text"] for line in body["lines"]] == MAIN.splitlines()[6:8]
    assert body["verified"] is True and body["commit_sha"] == "a" * 40
    assert database.get(f"{base}/files/content", params={"path": "no.py"}).status_code == 404


def test_chunk_only_repository_is_not_reported_as_verified(database):
    body = database.get("/api/v1/repositories/2/files/content", params={"path": "old.py"}).json()
    assert body["lines"][2] == {"line_number": 3, "text": "def old():"}
    assert body["verified"] is False


def test_database_repository_must_exist_and_be_ready(database):
    assert database.get("/api/v1/repositories/99/docs").status_code == 404
    assert database.get("/api/v1/repositories/3/docs").status_code == 400


def test_database_sync_queues_analysis(database, monkeypatch):
    queued = []

    def queue(repo_id, background_tasks):
        queued.append(repo_id)
        return "job-1"

    monkeypatch.setattr(workspace.IngestionService, "queue_analysis", queue)
    body = database.post("/api/v1/repositories/1/sync").json()
    assert (body["status"], body["job_id"], body["reindexed"]) == ("pending", "job-1", False)
    assert queued == [1]

    monkeypatch.setattr(settings, "DEMO_READ_ONLY", True)
    assert database.post("/api/v1/repositories/1/sync").status_code == 403
    assert queued == [1]
