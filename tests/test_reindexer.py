"""Incremental diffs and the SQLite workspace store that uses them."""

import asyncio
import hashlib
import json

import git
import pytest

from app.config import settings
from app.schemas.analysis import RepositoryStatisticsResponse
from app.schemas.question import QuestionListResponse, QuestionResponse
from app.schemas.repository import RepositoryDeleteResponse, RepositoryListResponse
from app.schemas.workspace import (
    ArchitectureResponse,
    FileContentResponse,
    RepositoryDocsResponse,
    SyncResponse,
)
from app.services.local_store import LocalWorkspaceStore, get_local_store
from app.services.reindexer import compute_file_sha256, diff_file_hashes, needs_reindex

CORE = '''"""Core module."""
from pkg.names import default_name


class Greeter:
    """Greets people."""

    def build_greeting(self, name=None):
        """Build a greeting for a person."""
        return "Hello " + (name or default_name())
'''
NAMES = 'def default_name():\n    """Return the fallback name."""\n    return "world"\n'


# ── Diffing ──────────────────────────────────────────────

def test_sha256_is_of_the_utf8_content():
    assert compute_file_sha256("é\n") == hashlib.sha256("é\n".encode("utf-8")).hexdigest()


def test_diff_groups_paths():
    diff = diff_file_hashes({"a": "1", "b": "1", "c": "1"}, {"d": "1", "b": "2", "a": "1"})
    assert (diff.added, diff.modified, diff.deleted, diff.unchanged) == (
        ["d"], ["b"], ["c"], ["a"]
    )
    assert diff.has_changes
    assert not diff_file_hashes({"a": "1"}, {"a": "1"}).has_changes


@pytest.mark.parametrize("stored, head, force, expected", [
    ("a", "a", False, False),
    ("a", "a", True, True),
    ("a", "b", False, True),
    (None, "a", False, True),
    ("a", None, False, True),
    (None, None, False, True),
])
def test_needs_reindex(stored, head, force, expected):
    assert needs_reindex(stored, head, force) is expected


# ── Local store ──────────────────────────────────────────

def commit_all(repository, message="change"):
    repository.git.add(A=True)
    author = git.Actor("Test", "test@example.com")
    return repository.index.commit(message, author=author, committer=author).hexsha


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """Never call a real model, whatever the developer's environment contains."""
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    monkeypatch.setattr(settings, "GCP_PROJECT", "")


@pytest.fixture
def project(tmp_path):
    """A Git repository with two Python modules and one unsupported file."""
    root = tmp_path / "project"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "core.py").write_bytes(CORE.encode())
    (root / "pkg" / "names.py").write_bytes(NAMES.encode())
    (root / "logo.png").write_bytes(b"png")
    with git.Repo.init(root, initial_branch="trunk") as repository:
        repository.create_remote("origin", "https://user:secret@example.com/o/project.git")
        commit_all(repository)
        yield root, repository


@pytest.fixture
def store(tmp_path):
    return LocalWorkspaceStore(tmp_path / "state" / "workspace.db")


@pytest.fixture
def indexed(store, project):
    return store.index_local_repo(project[0])["id"]


def test_indexing_records_revision_and_scope(store, project):
    root, repository = project
    repo = store.index_local_repo(root, name="demo")

    assert repo["commit_sha"] == repository.head.commit.hexsha
    assert (repo["name"], repo["branch"], repo["status"]) == ("demo", "trunk", "ready")
    assert repo["repo_url"] == "https://example.com/o/project.git"  # no credentials
    assert (repo["total_files"], repo["total_lines"]) == (2, 13)
    assert repo["indexed_scope"]["skipped_files"] == 1
    assert repo["indexed_scope"]["uncommitted_files"] == 0
    assert store.get_repository(repo["id"]) == repo
    with pytest.raises(NotADirectoryError):
        store.index_local_repo(root / "missing")


def test_indexing_the_same_directory_updates_it(store, project, indexed):
    again = store.index_local_repo(project[0])
    assert again["id"] == indexed
    assert store.list_repositories()["total"] == 1


def test_listing_filters_and_pages(store, indexed, tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "a.py").write_text("x = 1\n")
    other = store.index_local_repo(plain, name="Other_Repo")
    assert other["commit_sha"] is None

    listing = store.list_repositories()
    assert [repo["id"] for repo in listing["repositories"]] == [other["id"], indexed]
    RepositoryListResponse.model_validate(listing)
    assert store.list_repositories(search="other_")["total"] == 1
    assert store.list_repositories(search="100%")["total"] == 0
    assert store.list_repositories(status_filter="failed")["total"] == 0
    page = store.list_repositories(limit=1, offset=1)
    assert (page["total"], [repo["id"] for repo in page["repositories"]]) == (2, [indexed])


def test_source_files_and_content(store, project, indexed):
    files = store.get_source_files(indexed)
    assert [(row["file_path"], row["content"]) for row in files] == [
        ("pkg/core.py", CORE), ("pkg/names.py", NAMES),
    ]
    assert files[1]["sha256"] == compute_file_sha256(NAMES)

    content = store.get_file_content(indexed, "pkg\\names.py", 1, 2)
    FileContentResponse.model_validate(content)
    assert content["content"] == "\n".join(NAMES.splitlines()[:2])
    assert (content["total_lines"], content["verified"]) == (3, True)
    assert content["commit_sha"] == project[1].head.commit.hexsha
    assert content["symbols"][0]["qualified_name"] == "default_name"

    assert store.get_file_content(indexed, "pkg/none.py") is None
    assert store.get_file_content(99, "pkg/names.py") is None
    assert store.get_file_content(indexed, "pkg/names.py", 50)["verified"] is False


@pytest.mark.parametrize("arguments", [
    ("../x.py",), ("pkg/../../x.py",), ("/etc/passwd",), ("C:/x.py",), ("",),
    ("pkg/names.py", 0), ("pkg/names.py", 3, 2),
])
def test_unsafe_paths_and_invalid_ranges_are_rejected(store, indexed, arguments):
    with pytest.raises(ValueError):
        store.get_file_content(indexed, *arguments)


def test_docs_architecture_and_chunks(store, indexed):
    docs = RepositoryDocsResponse.model_validate(store.get_docs(indexed))
    assert (docs.repository_name, docs.indexed_scope.skipped_files) == ("project", 1)
    assert docs.modules[0].module_docstring == "Core module."

    graph = ArchitectureResponse.model_validate(store.get_architecture(indexed))
    assert [(e.source, e.target, e.line_number, e.statement) for e in graph.edges] == [
        ("pkg/core.py", "pkg/names.py", 2, "from pkg.names import default_name")
    ]
    assert [
        (chunk["file_path"], chunk["symbol_name"], chunk["line_start"])
        for chunk in store.get_chunks(indexed)
    ] == [
        ("pkg/core.py", None, 1),
        ("pkg/core.py", "Greeter", 5),
        ("pkg/core.py", "Greeter.build_greeting", 8),
        ("pkg/names.py", "default_name", 1),
    ]


def test_search_returns_pinned_verified_evidence(store, project, indexed):
    found = store.search_code(indexed, "Where is the greeting built?", top_k=2)
    best = found["results"][0]
    assert (best["file_path"], best["line_start"], best["line_end"]) == ("pkg/core.py", 8, 10)
    assert best["symbol_name"] == "Greeter.build_greeting"
    assert best["verified"] and best["snippet"] == "\n".join(CORE.splitlines()[7:10])
    assert best["commit_sha"] == found["commit_sha"] == project[1].head.commit.hexsha
    assert found["count"] == len(found["results"]) <= 2
    assert store.search_code(indexed, "zzzqqq")["results"] == []


def test_question_lifecycle(store, indexed):
    answer = store.answer_question(indexed, "How is the greeting built?")
    QuestionResponse.model_validate(answer)
    assert answer["model_used"] == "extractive-evidence"
    assert "`pkg/core.py:L8-L10`" in answer["answer"]
    assert answer["sources"][0]["file"] == "pkg/core.py"
    assert answer["confidence_score"] == answer["sources"][0]["relevance_score"]
    json.dumps(answer)

    unknown = store.answer_question(indexed, "zzzqqq?")
    assert "Insufficient evidence" in unknown["answer"]
    assert (unknown["sources"], unknown["confidence_score"]) == ([], 0.0)

    history = store.list_questions(indexed, limit=1)
    QuestionListResponse.model_validate(history)
    assert (history["total"], history["questions"]) == (2, [unknown])
    assert store.get_question(answer["question_id"]) == answer

    statistics = RepositoryStatisticsResponse.model_validate(store.get_statistics(indexed))
    assert statistics.code_statistics.total_functions == 2
    assert statistics.code_statistics.total_classes == 1
    assert statistics.usage_statistics.total_questions_asked == 2

    assert store.delete_question(answer["question_id"])["question_id"] == answer["question_id"]
    assert store.get_question(answer["question_id"]) is None
    assert store.delete_question(answer["question_id"]) is None


@pytest.mark.parametrize("generated, model, expected", [
    ("Written answer.", "gemini-test", "gemini-test"),
    ("Fallback text.", "extractive-fallback", "extractive-evidence"),
    (None, "gemini-test", "extractive-evidence"),
])
async def test_configured_model_is_used_when_it_answers(
    store, indexed, monkeypatch, generated, model, expected
):
    prompts = []

    class Provider:
        model_used = model

        async def generate_answer(self, prompt):
            prompts.append(prompt)
            await asyncio.sleep(0)
            return generated

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test")
    monkeypatch.setattr("app.services.llm.get_llm_provider", Provider)
    # Called directly from a running event loop on purpose.
    answer = store.answer_question(indexed, "How is the greeting built?")
    assert answer["model_used"] == expected
    assert "def build_greeting" in prompts[0]


def test_sync_reindexes_only_changed_files(store, project, indexed):
    root, repository = project
    before = {chunk["file_path"]: chunk["id"] for chunk in store.get_chunks(indexed)}
    first = repository.head.commit.hexsha

    result = store.sync_repo(indexed)
    SyncResponse.model_validate(result)
    assert (result["reindexed"], result["unchanged_files"]) == (False, 2)
    assert store.search_code(indexed, "wave")["results"] == []

    (root / "pkg" / "names.py").write_bytes(NAMES.replace("world", "there").encode())
    (root / "pkg" / "extra.py").write_bytes(b"def wave():\n    return 'hi'\n")
    second = commit_all(repository)
    result = store.sync_repo(indexed)

    assert (result["previous_commit_sha"], result["commit_sha"]) == (first, second)
    assert (
        result["changed_files"], result["added_files"], result["deleted_files"],
        result["unchanged_files"], result["reindexed"],
    ) == (1, 1, 0, 1, True)
    after = {chunk["file_path"]: chunk["id"] for chunk in store.get_chunks(indexed)}
    assert after["pkg/core.py"] == before["pkg/core.py"]
    assert after["pkg/names.py"] != before["pkg/names.py"]
    # Derived views follow the new index.
    assert store.search_code(indexed, "wave")["results"][0]["file_path"] == "pkg/extra.py"
    assert store.get_docs(indexed)["commit_sha"] == second

    (root / "pkg" / "extra.py").unlink()
    assert store.sync_repo(indexed)["deleted_files"] == 1
    assert store.search_code(indexed, "wave")["results"] == []
    assert store.sync_repo(indexed, force=True)["reindexed"] is True
    with pytest.raises(LookupError):
        store.sync_repo(99)


def test_uncommitted_files_are_not_cited_at_the_commit(store, project, indexed):
    root, repository = project
    (root / "pkg" / "names.py").write_bytes(NAMES.replace("world", "draft").encode())
    (root / "pkg" / "new.py").write_bytes(b"def untracked():\n    pass\n")
    store.sync_repo(indexed)

    assert store.get_repository(indexed)["indexed_scope"]["uncommitted_files"] == 2
    assert {
        path: store.get_file_content(indexed, path)["commit_sha"]
        for path in ("pkg/core.py", "pkg/names.py", "pkg/new.py")
    } == {
        "pkg/core.py": repository.head.commit.hexsha,
        "pkg/names.py": None,
        "pkg/new.py": None,
    }
    assert store.search_code(indexed, "untracked")["results"][0]["commit_sha"] is None

    sha = commit_all(repository)  # same content, now committed
    assert store.sync_repo(indexed)["reindexed"] is True
    assert store.get_file_content(indexed, "pkg/names.py")["commit_sha"] == sha


def test_failed_sync_keeps_the_previous_index(store, indexed, monkeypatch):
    monkeypatch.setattr(settings, "MAX_REPOSITORY_FILES", 1)
    result = store.sync_repo(indexed)
    SyncResponse.model_validate(result)
    assert (result["status"], result["reindexed"]) == ("failed", False)
    assert len(store.get_source_files(indexed)) == 2


def test_delete_repository_removes_everything_but_the_files(store, project, indexed):
    question = store.answer_question(indexed, "greeting")["question_id"]
    deleted = store.delete_repository(indexed)
    RepositoryDeleteResponse.model_validate(deleted)
    assert deleted["deleted_items"] == {"code_chunks": 4, "questions": 1, "source_files": 2}
    assert store.get_question(question) is None
    assert store.get_chunks(indexed) == store.get_source_files(indexed) == []
    assert (project[0] / "pkg" / "core.py").is_file()


def test_unknown_repository(store):
    assert store.get_repository(1) is None
    assert store.delete_repository(1) is None
    assert store.get_docs(1) is None
    assert store.get_architecture(1) is None
    assert store.search_code(1, "x") is None
    assert store.answer_question(1, "x") is None
    assert store.get_statistics(1) is None
    assert store.list_questions(1)["total"] == 0


def test_index_persists_between_instances(store, indexed):
    reopened = LocalWorkspaceStore(store.db_path)
    assert reopened.search_code(indexed, "greeting")["count"] > 0


# ── Activation ───────────────────────────────────────────

def test_store_is_enabled_by_environment_or_settings(tmp_path, monkeypatch):
    monkeypatch.delenv("ENABLE_LOCAL_STORE", raising=False)
    monkeypatch.delenv("LOCAL_WORKSPACE_DIR", raising=False)
    monkeypatch.setattr(settings, "ENABLE_LOCAL_STORE", False)
    assert get_local_store() is None

    monkeypatch.setenv("ENABLE_LOCAL_STORE", "0")
    assert get_local_store() is None
    monkeypatch.setenv("ENABLE_LOCAL_STORE", "True")
    monkeypatch.setenv("LOCAL_WORKSPACE_DIR", str(tmp_path / "env"))
    store = get_local_store()
    assert store.db_path.parent == (tmp_path / "env").resolve()
    assert get_local_store() is store

    monkeypatch.delenv("ENABLE_LOCAL_STORE")
    monkeypatch.delenv("LOCAL_WORKSPACE_DIR")
    monkeypatch.setattr(settings, "ENABLE_LOCAL_STORE", True)
    monkeypatch.setattr(settings, "LOCAL_WORKSPACE_DIR", str(tmp_path / "settings"))
    assert get_local_store().db_path.parent == (tmp_path / "settings").resolve()
