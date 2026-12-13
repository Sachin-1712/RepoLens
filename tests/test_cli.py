"""Command-line behaviour, offline and independent of the optional services."""

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import git
import pytest

from app import cli
from app.config import settings

ROOT = Path(__file__).resolve().parents[1]
GREETING = '''"""Greeting module."""
from pkg.names import default_name


def greet(name=None):
    """Build a greeting."""
    return "Hello " + (name or default_name())
'''
NAMES = '''def default_name():
    """Return the fallback name."""
    return "world"
'''


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    """No model, no inherited workspace, and no writes to the checkout's .cache."""
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    monkeypatch.setattr(settings, "GCP_PROJECT", "")
    monkeypatch.delenv("REPOLENS_LOCAL_WORKSPACE_DIR", raising=False)
    monkeypatch.setenv("LOCAL_WORKSPACE_DIR", str(tmp_path / "workspace"))
    monkeypatch.delenv("ENABLE_LOCAL_STORE", raising=False)


def make_source(root):
    package = root / "pkg"
    package.mkdir(parents=True)
    (package / "greeting.py").write_bytes(GREETING.encode())
    (package / "names.py").write_bytes(NAMES.encode())
    return root


@pytest.fixture
def source(tmp_path):
    return make_source(tmp_path / "sample")


@pytest.fixture
def run(capsys):
    """Run the CLI and return (exit code, stdout, stderr)."""

    def invoke(*argv):
        capsys.readouterr()
        try:
            code = cli.main([str(value) for value in argv])
        except SystemExit as exc:  # argparse usage errors
            code = exc.code
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return invoke


@pytest.fixture
def indexed(run, source):
    code, out, _ = run("index", source, "--json")
    assert code == 0
    return json.loads(out)


# ── Configuration ────────────────────────────────────────

def test_pyproject_declares_the_command_and_keeps_pytest_settings():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert config["project"]["name"] == "repolens"
    assert config["project"]["version"] == "2.0.0"
    assert config["project"]["requires-python"] == ">=3.11"
    assert config["project"]["scripts"] == {"repolens": "app.cli:main"}
    assert config["tool"]["pytest"]["ini_options"] == {
        "testpaths": ["tests"],
        "asyncio_mode": "auto",
        "python_files": ["test_*.py"],
        "python_functions": ["test_*"],
        "addopts": "-v --tb=short",
        "asyncio_default_fixture_loop_scope": "session",
    }


def test_workspace_default_prefers_the_repolens_variable(monkeypatch):
    monkeypatch.setenv("REPOLENS_LOCAL_WORKSPACE_DIR", "first")
    monkeypatch.setenv("LOCAL_WORKSPACE_DIR", "second")
    assert cli.build_parser().parse_args(["list"]).workspace == "first"
    monkeypatch.setenv("REPOLENS_LOCAL_WORKSPACE_DIR", "")
    assert cli.build_parser().parse_args(["list"]).workspace == "second"
    monkeypatch.delenv("LOCAL_WORKSPACE_DIR")
    assert cli.build_parser().parse_args(["list"]).workspace == ".cache/workspace"


def test_runs_as_a_module(source, tmp_path):
    command = [sys.executable, "-m", "app.cli", "index", str(source), "--json",
               "--workspace", str(tmp_path / "module")]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, encoding="utf-8", timeout=120)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["name"] == "sample"


@pytest.mark.parametrize("argv", [[], ["unknown"], ["ask", "sample", "why?", "--top-k", "0"],
                                  ["diff", ".", "--json", "--markdown"], ["export", "sample"]])
def test_usage_errors_exit_with_two(run, argv):
    code, out, err = run(*argv)
    assert code == 2
    assert not out
    assert "usage: repolens" in err


# ── index & list ─────────────────────────────────────────

def test_index_reports_the_repository(run, source, tmp_path):
    code, out, _ = run("index", source, "--name", "Demo", "--workspace", tmp_path / "other")
    assert code == 0
    assert "Indexed Demo (id 1)" in out
    assert "2 indexed" in out
    assert (tmp_path / "other" / "workspace.db").is_file()


def test_index_json_and_embeddings_flag(run, source):
    code, out, _ = run("index", source, "--embeddings", "--json")
    repo = json.loads(out)
    assert code == 0
    assert (repo["name"], repo["total_files"], repo["commit_sha"]) == ("sample", 2, None)
    # The preference is stored; no model is loaded until a question is asked.
    store = cli._open_store(os.environ["LOCAL_WORKSPACE_DIR"])
    assert store._row(repo["id"])["use_embeddings"] == 1


def test_reindexing_updates_in_place_and_keeps_the_name(run, source):
    run("index", source, "--name", "Demo")
    (source / "pkg" / "extra.py").write_text("EXTRA = 1\n", encoding="utf-8")
    repo = json.loads(run("index", source, "--json")[1])
    assert (repo["id"], repo["name"], repo["total_files"]) == (1, "Demo", 3)


def test_index_rejects_a_bad_directory_without_creating_a_workspace(run, tmp_path):
    code, out, err = run("index", tmp_path / "missing")
    assert code == 1
    assert not out
    assert err.startswith("error: Not a directory:")
    assert not (tmp_path / "workspace").exists()


def test_list_is_empty_without_creating_a_workspace(run, tmp_path):
    assert run("list", "--json")[:2] == (0, "[]\n")
    code, out, _ = run("list")
    assert code == 0
    assert "No repositories indexed" in out
    assert not (tmp_path / "workspace").exists()


def test_list_shows_every_repository(run, indexed, tmp_path):
    run("index", make_source(tmp_path / "second"))
    rows = json.loads(run("list", "--json")[1])
    assert [row["name"] for row in rows] == ["sample", "second"]
    assert rows[0] == {
        "id": indexed["id"], "name": "sample", "branch": indexed["branch"],
        "commit_sha": None, "files": 2, "lines": indexed["total_lines"],
    }
    code, out, _ = run("list")
    header, first, second = out.splitlines()
    assert code == 0
    assert header.split() == ["ID", "NAME", "BRANCH", "COMMIT", "FILES", "LINES"]
    assert first.split()[:2] == ["1", "sample"]
    assert second.split()[:2] == ["2", "second"]


def test_a_corrupt_workspace_is_reported(run, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "workspace.db").write_bytes(b"not a database, just some text" * 50)
    code, _, err = run("list")
    assert code == 1
    assert "workspace index cannot be used" in err


# ── ask ──────────────────────────────────────────────────

@pytest.mark.parametrize("reference", ["1", "sample", "SAMPLE"])
def test_ask_by_id_or_name(run, indexed, reference):
    code, out, _ = run("ask", reference, "Where is greet defined?", "--json")
    result = json.loads(out)
    assert code == 0
    assert result["repository_id"] == indexed["id"]
    assert result["model_used"] == "extractive-evidence"
    top = result["sources"][0]
    assert (top["file"], top["symbol_name"], top["verified"]) == ("pkg/greeting.py", "greet", True)


def test_ask_prints_the_answer_and_citations(run, indexed):
    code, out, _ = run("ask", "sample", "Where is greet defined?", "--top-k", "1")
    answer, _, citations = out.partition("\nCitations:\n")
    assert code == 0
    assert "pkg/greeting.py:L5-L7" in answer
    assert "[1] pkg/greeting.py:L5-L7  greet  (verified, working copy, relevance" in citations
    assert "[2]" not in citations
    assert "model: extractive-evidence" in citations


def test_ask_unknown_repository_lists_the_known_ones(run, indexed):
    for reference in ("nope", "99", "9" * 40):
        code, out, err = run("ask", reference, "Where is greet?")
        assert code == 1
        assert not out
        assert f"Unknown repository: {reference}. Indexed: sample (1)" in err


def test_ask_before_indexing_explains_what_to_do(run, tmp_path):
    code, _, err = run("ask", "sample", "Where is greet?")
    assert code == 1
    assert "repolens index" in err
    assert not (tmp_path / "workspace").exists()


def test_ask_rejects_an_ambiguous_name(run, indexed, tmp_path):
    run("index", make_source(tmp_path / "second"), "--name", "sample")
    code, _, err = run("ask", "sample", "Where is greet?")
    assert code == 1
    assert "Use an ID" in err
    assert run("ask", "2", "Where is greet?")[0] == 0


def test_ask_rejects_a_blank_question(run, indexed):
    code, _, err = run("ask", "sample", "  ")
    assert (code, err) == (1, "error: The question is empty.\n")


# ── diff ─────────────────────────────────────────────────

PAGE = {"slug": "pkg/core", "title": "Core", "category": "core", "summary": "Greets people.",
        "file_paths": ["pkg/greeting.py"], "file_count": 1, "symbol_count": 1, "line_count": 7,
        "primary_file": "pkg/greeting.py"}
EDGE = {"source": "pkg/greeting.py", "target": "pkg/names.py", "line_number": 2,
        "statement": "from pkg.names import default_name", "change_type": "added"}
DIFF = {
    "repository_id": 0, "base_ref": "HEAD", "head_ref": "WORKING", "files_changed": 1,
    "changed_files": ["pkg/greeting.py"],
    "added_symbols": [{"symbol_name": "greet", "kind": "function", "change_type": "added",
                       "file_path": "pkg/greeting.py", "line_start": 5, "line_end": 7}],
    "removed_symbols": [{"symbol_name": "hail", "kind": "function", "change_type": "removed",
                         "file_path": "pkg/greeting.py", "line_start": None}],
    "modified_symbols": [], "added_edges": [EDGE], "removed_edges": [],
    "affected_pages": [PAGE], "pr_markdown": "## Semantic changes – ✓\n\n",
}


@pytest.fixture
def repository(source):
    git.Repo.init(source).close()
    return source


@pytest.fixture
def fake_diff(monkeypatch):
    calls = []

    def build_semantic_diff(repo_path, base_ref=None, head_ref=None):
        calls.append((Path(repo_path), base_ref, head_ref))
        if base_ref == "bad":
            raise git.exc.BadName("bad")
        return DIFF

    monkeypatch.setitem(sys.modules, "app.services.git_diff",
                        SimpleNamespace(build_semantic_diff=build_semantic_diff))
    return calls


def test_diff_summary(run, repository, fake_diff):
    # A subdirectory is enough; the whole repository is compared.
    code, out, _ = run("diff", repository / "pkg", "--base", "main", "--head", "WORKING")
    assert code == 0
    assert [(path.resolve(), *refs) for path, *refs in fake_diff] == [
        (repository.resolve(), "main", "WORKING")
    ]
    assert out.startswith("HEAD -> WORKING: 1 files changed\n")
    assert "  + greet [function] pkg/greeting.py:L5\n" in out
    assert "  - hail [function] pkg/greeting.py\n" in out
    assert "  + pkg/greeting.py -> pkg/names.py\n" in out
    assert "Modified symbols" not in out
    assert "Affected pages: Core" in out


def test_diff_markdown_and_json(run, repository, fake_diff):
    assert run("diff", repository, "--markdown")[:2] == (0, "## Semantic changes – ✓\n")
    code, out, _ = run("diff", repository, "--json")
    assert code == 0
    assert json.loads(out) == DIFF
    assert [call[1:] for call in fake_diff] == [(None, None)] * 2


def test_diff_errors(run, repository, fake_diff, tmp_path, monkeypatch):
    code, _, err = run("diff", repository, "--base", "bad")
    assert code == 1
    assert "Cannot compare these revisions" in err

    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    code, _, err = run("diff", plain)
    assert code == 1
    assert "Not a Git repository" in err

    assert "Not a directory" in run("diff", tmp_path / "missing")[2]


def test_diff_without_the_service(run, repository, monkeypatch):
    monkeypatch.setitem(sys.modules, "app.services.git_diff", None)
    code, out, err = run("diff", repository)
    assert code == 1
    assert not out
    assert "Semantic diff is not available in this build" in err


# ── export ───────────────────────────────────────────────

@pytest.fixture
def fake_wiki(monkeypatch):
    """Wiki and diagram builders; returns the pages so tests can change them."""
    pages = [PAGE]

    def build_wiki_overview(repo_meta, source_files, chunks):
        assert repo_meta["name"] == "sample"
        assert source_files["pkg/names.py"] == NAMES
        assert any(chunk["symbol_name"] == "greet" for chunk in chunks)
        return {"headline": "A greeting library", "overview_markdown": "Overview – text.",
                "architecture_mermaid": "flowchart TD\n  a --> b", "pages": pages}

    def build_wiki_page(slug, repo_meta, source_files, chunks):
        if slug == "gone":
            return None
        return {"title": "Core", "narrative_markdown": f"About {slug}.", "mermaid_diagram": None,
                "citations": [{"file_path": "pkg/greeting.py", "line_start": 5, "line_end": 7,
                               "symbol_name": "greet"}]}

    def diagram(text):
        return lambda source_files, commit_sha=None: {"mermaid": text}

    monkeypatch.setitem(sys.modules, "app.services.wiki", SimpleNamespace(
        build_wiki_overview=build_wiki_overview, build_wiki_page=build_wiki_page))
    monkeypatch.setitem(sys.modules, "app.services.diagrams", SimpleNamespace(
        build_class_diagram=diagram("classDiagram\n  class A"),
        build_sequence_diagram=diagram("sequenceDiagram\n  A->>B: greet")))
    return pages


def test_export_writes_the_wiki(run, indexed, fake_wiki, tmp_path):
    out_dir = tmp_path / "docs" / "wiki"
    code, out, _ = run("export", "sample", "--out", out_dir)
    assert code == 0
    assert "Exported sample (id 1)" in out
    overview = (out_dir / "OVERVIEW.md").read_text(encoding="utf-8")
    assert overview.startswith("# sample\n")
    assert "Overview – text." in overview
    assert "```mermaid\nflowchart TD\n  a --> b\n```" in overview
    assert "- [Core](pages/pkg/core.md): Greets people." in overview
    page = (out_dir / "pages" / "pkg" / "core.md").read_text(encoding="utf-8")
    assert "About pkg/core." in page
    assert "- `pkg/greeting.py:L5-L7` `greet`" in page
    assert (out_dir / "diagrams" / "class.mmd").read_bytes() == b"classDiagram\n  class A\n"
    assert (out_dir / "diagrams" / "sequence.mmd").read_text().startswith("sequenceDiagram")


def test_export_json_keeps_every_page_inside_the_output(run, indexed, fake_wiki, tmp_path):
    slugs = ["../../escape", "C:\\evil", "con", "a b", "a?b", "gone", ".."]
    fake_wiki[:] = [{**PAGE, "slug": slug} for slug in slugs]
    out_dir = tmp_path / "wiki"
    code, out, _ = run("export", "1", "--out", out_dir, "--json")
    result = json.loads(out)
    assert code == 0
    assert result["files"] == sorted([
        "OVERVIEW.md", "diagrams/class.mmd", "diagrams/sequence.mmd", "pages/C-/evil.md",
        "pages/_con.md", "pages/a-b-2.md", "pages/a-b.md", "pages/escape.md", "pages/page.md",
    ])
    written = [path.relative_to(out_dir).as_posix() for path in out_dir.rglob("*") if path.is_file()]
    assert sorted(written) == result["files"]
    assert not (tmp_path / "escape.md").exists()


def test_export_errors_write_nothing(run, indexed, fake_wiki, tmp_path, monkeypatch):
    out_dir = tmp_path / "wiki"
    code, _, err = run("export", "nope", "--out", out_dir)
    assert code == 1
    assert "Unknown repository: nope" in err
    monkeypatch.setitem(sys.modules, "app.services.wiki", None)
    code, _, err = run("export", "sample", "--out", out_dir)
    assert code == 1
    assert "Wiki export is not available in this build" in err
    assert not out_dir.exists()


# ── serve, mcp & eval ────────────────────────────────────

@pytest.fixture
def served(monkeypatch):
    import uvicorn

    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **options: calls.append((app, options)))
    return calls


def test_serve_indexes_then_launches(run, source, served, tmp_path):
    second = make_source(tmp_path / "second")
    third = make_source(tmp_path / "a=b")
    workspace = tmp_path / "served"
    code, out, _ = run("serve", "--workspace", workspace, "--repo", f"Demo={source}", second,
                       "--repo", third, "--port", "9001")
    assert code == 0
    assert served == [("app.main:app", {"host": "127.0.0.1", "port": 9001})]
    assert os.environ["ENABLE_LOCAL_STORE"] == "true"
    assert Path(os.environ["LOCAL_WORKSPACE_DIR"]) == workspace.resolve()
    assert "http://127.0.0.1:9001" in out
    rows = json.loads(run("list", "--workspace", workspace, "--json")[1])
    assert [row["name"] for row in rows] == ["Demo", "second", "a=b"]


def test_serve_rejects_a_bad_target_before_indexing(run, source, served, tmp_path):
    code, _, err = run("serve", "--repo", source, f"Demo={tmp_path / 'missing'}")
    assert code == 1
    assert "Not a directory" in err
    assert not served
    assert not (tmp_path / "workspace").exists()


def test_mcp_speaks_json_rpc_on_stdout(indexed):
    request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                          "params": {"name": "list_repositories", "arguments": {}}})
    result = subprocess.run([sys.executable, "-m", "app.cli", "mcp"], input=request + "\n",
                            cwd=ROOT, capture_output=True, encoding="utf-8", timeout=120)
    assert result.returncode == 0, result.stderr
    response = json.loads(result.stdout)
    assert response["result"]["structuredContent"]["repositories"][0]["name"] == "sample"


def test_eval_forwards_its_options(run, monkeypatch, tmp_path):
    from eval import run_eval

    calls = []
    monkeypatch.setattr(run_eval, "main", lambda argv: calls.append((argv, Path.cwd())) or 1)
    monkeypatch.chdir(tmp_path)
    assert run("eval", "--repos-dir", "clones", "--clone-missing", "--mode", "evidence")[0] == 1
    assert calls == [(
        ["--repos-dir", str((tmp_path / "clones").resolve()), "--mode", "evidence",
         "--clone-missing"],
        ROOT,
    )]
    assert Path.cwd() == tmp_path
