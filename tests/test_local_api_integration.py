"""End-to-end integration tests for the real FastAPI app backed by LocalWorkspaceStore."""

import git
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.services.local_store import _store_for, get_local_store


APP_PY = '''"""Sample service module."""
from pkg.helper import compute_total


def handle_request(items):
    """Process incoming items and sum totals."""
    return compute_total(items)
'''

HELPER_PY = '''"""Calculation helpers."""


def compute_total(items):
    """Sum numeric items safely."""
    return sum(items)
'''


@pytest.fixture
def local_app_client(tmp_path, monkeypatch):
    """Configure a real local git repository and TestClient over app.main.app."""
    repo_dir = tmp_path / "sample_repo"
    pkg_dir = repo_dir / "pkg"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    (pkg_dir / "app.py").write_text(APP_PY, encoding="utf-8")
    (pkg_dir / "helper.py").write_text(HELPER_PY, encoding="utf-8")

    git_repo = git.Repo.init(repo_dir)
    with git_repo.config_writer() as cfg:
        cfg.set_value("user", "name", "RepoLens Test")
        cfg.set_value("user", "email", "test@repolens.local")
    git_repo.index.add(["pkg/__init__.py", "pkg/app.py", "pkg/helper.py"])
    commit = git_repo.index.commit("Initial commit")
    git_repo.close()

    workspace_dir = tmp_path / "workspace"
    monkeypatch.setenv("ENABLE_LOCAL_STORE", "true")
    monkeypatch.setenv("LOCAL_WORKSPACE_DIR", str(workspace_dir))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.delenv("USE_VERTEX_AI", raising=False)
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    monkeypatch.setattr(settings, "USE_VERTEX_AI", False)
    monkeypatch.setattr(settings, "GCP_PROJECT", "")
    _store_for.cache_clear()

    store = get_local_store()
    assert store is not None
    indexed = store.index_local_repo(repo_dir, name="sample_repo")

    with TestClient(app) as client:
        yield client, indexed["id"], commit.hexsha, repo_dir

    _store_for.cache_clear()


def test_local_workspace_end_to_end_flows(local_app_client):
    client, repo_id, commit_sha, repo_dir = local_app_client

    ui_res = client.get("/ui/")
    assert ui_res.status_code == 200
    assert "RepoLens" in ui_res.text

    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["status"] == "healthy"
    assert health.json()["services"]["database"] == "local_sqlite"

    caps = client.get("/api/v1/capabilities")
    assert caps.status_code == 200
    caps_json = caps.json()
    assert caps_json["storage_mode"] == "local"
    assert caps_json["workspace"]["mcp"] is True
    assert caps_json["workspace"]["wiki"] is True
    assert caps_json["workspace"]["diagrams"] is True
    assert caps_json["workspace"]["diff"] is True
    assert caps_json["workspace"]["streaming_chat"] is True

    listing = client.get("/api/v1/repositories")
    assert listing.status_code == 200
    assert listing.json()["total"] == 1
    assert listing.json()["repositories"][0]["commit_sha"] == commit_sha

    detail = client.get(f"/api/v1/repositories/{repo_id}")
    assert detail.status_code == 200
    assert detail.json()["name"] == "sample_repo"

    docs = client.get(f"/api/v1/repositories/{repo_id}/docs")
    assert docs.status_code == 200
    assert docs.json()["commit_sha"] == commit_sha
    assert docs.json()["indexed_scope"]["indexed_files"] == 3

    arch = client.get(f"/api/v1/repositories/{repo_id}/architecture")
    assert arch.status_code == 200
    edges = arch.json()["edges"]
    assert any(e["source"] == "pkg/app.py" and e["target"] == "pkg/helper.py" for e in edges)

    files = client.get(f"/api/v1/repositories/{repo_id}/files")
    assert files.status_code == 200
    assert files.json()["total_files"] == 3

    content = client.get(
        f"/api/v1/repositories/{repo_id}/files/content",
        params={"path": "pkg/helper.py", "start_line": 4, "end_line": 6},
    )
    assert content.status_code == 200
    assert content.json()["verified"] is True
    assert content.json()["commit_sha"] == commit_sha
    assert content.json()["lines"][0]["text"] == "def compute_total(items):"

    asked = client.post(
        f"/api/v1/repositories/{repo_id}/questions",
        json={"question": "How does compute_total sum items?"},
    )
    assert asked.status_code == 200
    q_body = asked.json()
    assert q_body["commit_sha"] == commit_sha
    assert q_body["sources"][0]["file"] == "pkg/helper.py"
    assert q_body["sources"][0]["verified"] is True

    history = client.get(f"/api/v1/repositories/{repo_id}/questions")
    assert history.status_code == 200
    assert history.json()["total"] == 1

    fetched = client.get(f"/api/v1/questions/{q_body['question_id']}")
    assert fetched.status_code == 200
    assert fetched.json()["question_id"] == q_body["question_id"]

    stats = client.get(f"/api/v1/repositories/{repo_id}/statistics")
    assert stats.status_code == 200
    assert stats.json()["usage_statistics"]["total_questions_asked"] == 1

    wiki = client.get(f"/api/v1/repositories/{repo_id}/wiki")
    assert wiki.status_code == 200
    assert wiki.json()["commit_sha"] == commit_sha
    assert wiki.json()["pages"]

    class_diag = client.get(f"/api/v1/repositories/{repo_id}/diagrams/class")
    assert class_diag.status_code == 200
    assert class_diag.json()["mermaid"].startswith("classDiagram")

    seq_diag = client.get(
        f"/api/v1/repositories/{repo_id}/diagrams/sequence",
        params={"symbol": "handle_request"},
    )
    assert seq_diag.status_code == 200
    assert any(s["callee_symbol"] == "compute_total" for s in seq_diag.json()["steps"])

    commits_res = client.get(f"/api/v1/repositories/{repo_id}/commits")
    assert commits_res.status_code == 200
    assert len(commits_res.json()["commits"]) == 1

    search_res = client.get(
        f"/api/v1/repositories/{repo_id}/search",
        params={"q": "compute_total"},
    )
    assert search_res.status_code == 200
    assert any(hit["title"] == "compute_total" for hit in search_res.json()["hits"])

    stream_res = client.post(
        f"/api/v1/repositories/{repo_id}/chat/stream",
        json={"question": "How does compute_total work?"},
    )
    assert stream_res.status_code == 200
    assert stream_res.headers["content-type"].startswith("text/event-stream")
    assert "event: citations" in stream_res.text
    assert "event: done" in stream_res.text

    eval_res = client.get("/api/v1/eval/results")
    assert eval_res.status_code == 200
    assert {"baseline", "evidence"} <= eval_res.json()["modes"].keys()

    (repo_dir / "pkg" / "helper.py").write_text(
        HELPER_PY + "\ndef extra():\n    return 1\n",
        encoding="utf-8",
    )
    synced = client.post(f"/api/v1/repositories/{repo_id}/sync")
    assert synced.status_code == 200
    assert synced.json()["changed_files"] == 1
    assert synced.json()["reindexed"] is True

    diff_res = client.get(f"/api/v1/repositories/{repo_id}/diff")
    assert diff_res.status_code == 200
    assert diff_res.json()["head_ref"] == "WORKING"
    assert any(s["symbol_name"] == "extra" for s in diff_res.json()["added_symbols"])

    deleted_q = client.delete(f"/api/v1/questions/{q_body['question_id']}")
    assert deleted_q.status_code == 200

    deleted_repo = client.delete(f"/api/v1/repositories/{repo_id}")
    assert deleted_repo.status_code == 200
    assert deleted_repo.json()["deleted_items"]["code_chunks"] >= 1
