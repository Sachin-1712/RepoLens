"""Code wiki, diagrams, semantic diffs, and their endpoints. Never uses the network."""

import json
import re
import types
from pathlib import Path

import git
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.api import wiki as wiki_api
from app.config import settings
from app.database import get_db
from app.models.code_chunk import CodeChunk
from app.models.question import Question
from app.models.repository import Repository
from app.models.source_file import SourceFile
from app.services import git_diff
from app.services.diagrams import MAX_DIAGRAM_CLASSES, build_class_diagram, build_sequence_diagram
from app.services.git_diff import (
    EMPTY_TREE,
    GitUnavailableError,
    UnknownRefError,
    build_semantic_diff,
    list_recent_commits,
)
from app.services.local_store import LocalWorkspaceStore
from app.services.reindexer import compute_file_sha256
from app.services.wiki import (
    build_wiki_overview,
    build_wiki_page,
    classify_file,
    get_code_index,
    global_search,
)

README = """# Shop

[![build](https://example.test/b.svg)](https://example.test)

Shop is a small order service that prices carts and records payments.

```python
import shop
```
"""
INIT = '''"""Order handling for a small shop."""

from .service import OrderService, checkout
'''
MODELS = '''"""Domain objects."""


class Entity:
    """Something with an identifier."""

    def __init__(self, id):
        self.id = id


class Cart(Entity):
    """Items a customer wants to buy."""

    def __init__(self, id, items):
        super().__init__(id)
        self.items = items
        self._total = None

    def total(self) -> int:
        """Add up the price of every item."""
        return sum(self.items)
'''
GATEWAY = '''"""Talks to the payment provider."""

from .models import Cart


class Gateway:
    """Charges carts."""

    def charge(self, cart: Cart) -> int:
        """Charge the total of a cart."""
        return self._send(cart.total())

    def _send(self, amount):
        return amount
'''
SERVICE = '''"""Coordinates carts and payments."""

from typing import Optional

from .gateway import Gateway
from .models import Cart


class OrderService:
    """Places orders."""

    def __init__(self, gateway: Optional[Gateway] = None):
        self.gateway = gateway or Gateway()

    def place(self, items):
        """Create a cart and charge it."""
        cart = Cart(1, items)
        receipt = self.gateway.charge(cart)
        return format_receipt(receipt)


def format_receipt(amount):
    """Render the paid amount."""
    return f"Paid {amount}"


def checkout(items):
    """Place an order with the default gateway."""
    return OrderService().place(items)
'''
TESTS = '''from shop.service import checkout


class CheckoutHelper:
    pass


def test_checkout():
    assert checkout([1, 2]) == "Paid 3"
'''
SOURCES = {
    "README.md": README,
    "LICENSE.txt": "Permission is hereby granted to anyone reading this text.\n",
    ".github/ISSUE_TEMPLATE.md": "Describe the problem.\n",
    "docs/guide.md": "# Guide\n\nHow to place an order with the shop service.\n",
    "setup.py": "from setuptools import setup\n\nsetup()\n",
    "src/shop/__init__.py": INIT,
    "src/shop/gateway.py": GATEWAY,
    "src/shop/models.py": MODELS,
    "src/shop/service.py": SERVICE,
    "tests/test_service.py": TESTS,
}
META = {"id": 7, "name": "shop", "branch": "main", "commit_sha": "c" * 40}
CITED = re.compile(r"`([\w./-]+):L(\d+)-L(\d+)`")
TYPES = Path(__file__).resolve().parents[1] / "web" / "src" / "types" / "api.ts"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """No test may reach a model, whatever the developer's .env configures."""
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.delenv("USE_VERTEX_AI", raising=False)
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    monkeypatch.setattr(settings, "USE_VERTEX_AI", False)
    monkeypatch.setattr(settings, "GCP_PROJECT", "")


def _write(root, files):
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8"))


def _init(root, files=SOURCES):
    """Create a repository with one commit."""
    root.mkdir(parents=True, exist_ok=True)
    _write(root, files)
    repository = git.Repo.init(root, initial_branch="main")
    with repository.config_writer() as config:
        config.set_value("user", "name", "RepoLens Test")
        config.set_value("user", "email", "test@repolens.local")
        config.set_value("core", "autocrlf", "false")
        config.set_value("commit", "gpgsign", "false")
    _commit(repository, "Initial commit")
    return repository


def _commit(repository, message):
    repository.git.add("--all")
    repository.git.commit("-m", message)
    return repository.head.commit.hexsha


@pytest.fixture
def repo(tmp_path):
    repository = _init(tmp_path / "shop")
    yield repository
    repository.close()


def _assert_spans_exist(markdown, sources=SOURCES):
    found = CITED.findall(markdown)
    assert found
    for path, start, end in found:
        assert 1 <= int(start) <= int(end) <= len(sources[path].splitlines()), (path, start, end)
    return found


def _names(items, key="symbol_name"):
    return {item[key] for item in items}


# ── Classification ───────────────────────────────────────

@pytest.mark.parametrize("path, category", [
    ("src/requests/sessions.py", "core"), ("src/flask/testing.py", "core"), ("web/src/App.tsx", "core"),
    ("tests/test_x.py", "tests"), ("test_api.py", "tests"), ("pkg/conftest.py", "tests"),
    ("web/src/App.test.tsx", "tests"),
    ("docs/conf.py", "docs"), ("README.md", "docs"), ("CHANGELOG.md", "docs"), ("examples/a.py", "docs"),
    (".github/workflows/x.py", "config"), (".github/SECURITY.md", "config"),
    ("LICENSE", "config"), ("LICENSE.txt", "config"), ("requirements-dev.txt", "config"),
    ("setup.py", "config"), ("vite.config.ts", "config"),
])
def test_files_are_classified(path, category):
    assert classify_file(path) == category


def test_repository_of_only_scripts_still_has_core_pages():
    overview = build_wiki_overview(META, {"scripts/run.py": "def main():\n    return 1\n"})
    assert [page["category"] for page in overview["pages"]] == ["core"]


# ── Call graph ───────────────────────────────────────────

def test_calls_resolve_through_types_imports_and_inheritance():
    index = get_code_index(SOURCES)

    def callees(name):
        return [(s.callee.qualified_name, s.line) for s in index.calls_from(index.find_symbol(name))]

    # A local variable, an attribute typed by its annotation, and a module function.
    assert callees("OrderService.place") == [
        ("Cart", 17), ("Gateway.charge", 18), ("format_receipt", 19),
    ]
    assert callees("Gateway.charge") == [("Cart.total", 11), ("Gateway._send", 11)]
    assert callees("Cart.__init__") == [("Entity.__init__", 15)]


def test_unresolvable_calls_are_not_guessed():
    index = get_code_index({"a.py": (
        "def send():\n    pass\n\n\n"
        "def shadowed(send):\n    send()\n\n\n"
        "def dynamic(thing):\n    thing.send()\n    getattr(thing, 'send')()\n"
    )})
    assert index.calls_to(index.find_symbol("send")) == []


def test_symbols_are_found_by_every_spelling():
    index = get_code_index(SOURCES)
    place = index.find_symbol("OrderService.place")
    for name in ("place", "place()", "shop.service.OrderService.place",
                 "src/shop/service.py::OrderService.place"):
        assert index.find_symbol(name) is place
    assert index.find_symbol("missing") is None and index.find_symbol("") is None


def test_overloads_and_property_setters_collapse_into_one_symbol():
    index = get_code_index({"a.py": (
        "from typing import overload\n\n\n"
        "@overload\ndef f(a: int): ...\n\n\ndef f(a):\n    return a\n\n\n"
        "class C:\n    @property\n    def x(self):\n        return 1\n\n"
        "    @x.setter\n    def x(self, value):\n        pass\n"
    )})
    assert [s.qualified_name for s in index.file_symbols["a.py"]] == ["f", "C", "C.x"]
    assert index.find_symbol("f").line_start == 8
    assert index.find_symbol("C.x").line_start == 13


# ── Overview ─────────────────────────────────────────────

def test_overview_describes_core_code_only():
    overview = build_wiki_overview(META, SOURCES)
    assert overview["repository_id"] == 7 and overview["commit_sha"] == "c" * 40
    assert overview["headline"].startswith("Shop is a small order service")
    assert overview["indexed_scope"]["indexed_files"] == len(SOURCES)
    assert [item["name"] for item in overview["subsystems"]] == ["shop"]
    assert {path for item in overview["subsystems"] for page in item["pages"]
            for path in page["file_paths"]} == {p for p in SOURCES if p.startswith("src/")}
    assert all(e["file_path"].startswith("src/") for e in overview["entry_points"])
    assert {page["category"] for page in overview["pages"]} == {"core", "tests", "docs", "config"}
    slugs = [page["slug"] for page in overview["pages"]]
    assert len(slugs) == len(set(slugs))
    assert {"shop", "shop/service", "tests"} <= set(slugs)


def test_overview_entry_points_have_real_callers_and_callees():
    entries = {e["qualified_name"]: e for e in build_wiki_overview(META, SOURCES)["entry_points"]}
    place = entries["OrderService.place"]
    assert place["callers"] == [
        {"symbol_name": "checkout", "file_path": "src/shop/service.py", "line_number": 29}
    ]
    assert {"symbol_name": "Gateway.charge", "file_path": "src/shop/gateway.py",
            "line_number": 9} in place["callees"]


def test_overview_markdown_is_sectioned_and_cites_existing_lines():
    markdown = build_wiki_overview(META, SOURCES)["overview_markdown"]
    for heading in ("## What shop is", "## Architecture at a glance", "## Subsystems",
                    "## Key entry points", "## Control flow from"):
        assert heading in markdown
    assert "build](https" not in markdown  # badges are not prose
    assert ("README.md", "5", "5") in _assert_spans_exist(markdown)


def test_architecture_mermaid_connects_modules_with_safe_ids():
    mermaid = build_wiki_overview(META, SOURCES)["architecture_mermaid"]
    lines = mermaid.splitlines()
    assert lines[0] == "flowchart TD"
    assert "n_shop_service --> n_shop_gateway" in mermaid
    for line in lines[1:]:
        assert re.fullmatch(r'    (\w+\["[^"]+"\]|\w+ -->(\|\d+\|)? \w+)', line), line


def test_mermaid_labels_do_not_turn_dunders_bold():
    sources = {"p/__init__.py": "", "p/__version__.py": "def v():\n    pass\n",
               "p/b.py": "from .__version__ import v\n\n\ndef b():\n    v()\n"}
    assert r"\_\_version\_\_" in build_wiki_overview(META, sources)["architecture_mermaid"]


@pytest.mark.parametrize("sources", [
    {}, {"README.md": ""}, {"a.py": ""}, {"a.py": "def broken(:\n"}, {"a.js": "export const a = 1;\n"},
    {"a.py": "\ufeffclass A:\n    pass\n"},
])
def test_degenerate_repositories_do_not_fail(sources):
    overview = build_wiki_overview(META, sources)
    assert overview["architecture_mermaid"].startswith("flowchart TD")
    for page in overview["pages"]:
        assert build_wiki_page(page["slug"], META, sources)["slug"] == page["slug"]
    assert build_class_diagram(sources)["mermaid"].startswith("classDiagram")
    assert build_sequence_diagram(sources)["mermaid"].startswith("sequenceDiagram")
    global_search("a", META, sources)


# ── Pages ────────────────────────────────────────────────

def test_module_page_explains_symbols_flow_and_dependencies():
    page = build_wiki_page("shop/service", META, SOURCES)
    assert page["title"] == "shop.service" and page["file_paths"] == ["src/shop/service.py"]
    narrative = page["narrative_markdown"]
    for heading in ("## Purpose", "## Module walkthrough", "### `OrderService`",
                    "## Data and control flow", "## Dependencies", "## Tests"):
        assert heading in narrative
    assert "Coordinates carts and payments." in narrative
    assert "`tests/test_service.py` imports it" in narrative

    symbols = {s["qualified_name"]: s for s in page["key_symbols"]}
    assert _names(symbols["OrderService.place"]["callees"]) == {
        "Cart", "Gateway.charge", "format_receipt",
    }
    assert _names(symbols["format_receipt"]["callers"]) == {"OrderService.place"}
    assert {edge["target"] for edge in page["imports_from"]} == {
        "src/shop/gateway.py", "src/shop/models.py",
    }
    # Test files import it too, but they are not part of the architecture.
    assert {edge["source"] for edge in page["imported_by"]} == {"src/shop/__init__.py"}
    assert page["mermaid_diagram"].startswith("flowchart LR")


def test_page_citations_cover_the_narrative_and_are_verified():
    page = build_wiki_page("shop/service", META, SOURCES)
    cited = {(c["file_path"], str(c["line_start"]), str(c["line_end"])) for c in page["citations"]}
    assert set(_assert_spans_exist(page["narrative_markdown"])) == cited
    for citation in page["citations"]:
        lines = SOURCES[citation["file_path"]].splitlines()
        quoted = "\n".join(lines[citation["line_start"] - 1:citation["line_end"]])
        assert citation["verified"] is True
        assert quoted.startswith(citation["snippet"])


def test_uncommitted_files_are_not_cited_at_the_commit():
    meta = {**META, "pinned_files": {"src/shop/service.py"}}
    commits = {
        c["file_path"]: c["commit_sha"]
        for c in build_wiki_page("shop/service", meta, SOURCES)["citations"]
    }
    assert commits["src/shop/service.py"] == "c" * 40
    assert commits["src/shop/gateway.py"] is None


def test_every_listed_page_can_be_built():
    for page in build_wiki_overview(META, SOURCES)["pages"]:
        detail = build_wiki_page(page["slug"], META, SOURCES)
        assert detail["category"] == page["category"]
        _assert_spans_exist(detail["narrative_markdown"])


def test_unknown_page_is_none():
    assert build_wiki_page("shop/nothing", META, SOURCES) is None


# ── Search ───────────────────────────────────────────────

def test_search_groups_pages_symbols_files_and_code():
    result = global_search("gateway", META, SOURCES)
    assert {hit["kind"] for hit in result["hits"]} == {"page", "symbol", "file", "code"}
    scores = [hit["score"] for hit in result["hits"]]
    assert scores == sorted(scores, reverse=True) and all(0 < score <= 1 for score in scores)
    symbol = next(hit for hit in result["hits"] if hit["kind"] == "symbol")
    assert (symbol["title"], symbol["page_slug"]) == ("Gateway", "shop/gateway")
    assert (symbol["line_start"], symbol["line_end"]) == (6, 14)


def test_search_ranks_exact_symbols_first_and_respects_the_limit():
    result = global_search("Cart.total", META, SOURCES, limit=3)
    assert result["hits"][0]["title"] == "Cart.total"
    assert len(result["hits"]) == 3 <= result["total"]


def test_search_finds_code_by_meaning():
    hits = global_search("add up the price of items", META, SOURCES)["hits"]
    assert any(hit["kind"] == "code" and hit["title"] == "Cart.total" for hit in hits)


def test_search_without_matches_is_empty():
    for query in ("zzqqxx", "   "):
        assert global_search(query, META, SOURCES)["hits"] == []


# ── Class diagram ────────────────────────────────────────

def test_class_diagram_describes_classes_and_relations():
    result = build_class_diagram(SOURCES, "abc")
    classes = {item["name"]: item for item in result["classes"]}
    assert result["commit_sha"] == "abc" and result["available_groups"] == ["shop"]
    assert set(classes) == {"Entity", "Cart", "Gateway", "OrderService"}
    cart = classes["Cart"]
    assert cart["bases"] == ["Entity"] and cart["attributes"] == ["items", "_total"]
    assert (cart["line_start"], cart["line_end"]) == (11, 21)
    total = next(method for method in cart["methods"] if method["name"] == "total")
    assert total["signature"] == "def total(self) -> int:"
    assert (total["line_start"], total["line_end"]) == (19, 21)
    assert result["relations"] == [
        {"source": "Cart", "target": "Entity", "kind": "inherits"},
        {"source": "OrderService", "target": "Gateway", "kind": "composes"},
    ]


def _assert_valid_class_mermaid(mermaid):
    lines = mermaid.splitlines()
    assert lines[:2] == ["classDiagram", "    direction TB"]
    declared, inside = set(), False
    for line in lines[2:]:
        if inside:
            inside = line != "    }"
            assert not inside or re.fullmatch(r"        [+\-…][\w\\ ,…]+(\([\w\\ ,…]*\))?", line), line
            continue
        opened = re.fullmatch(r'    class (\w+)\["[^"]+"\]( \{)?', line)
        if opened:
            declared.add(opened[1])
            inside = bool(opened[2])
            continue
        relation = re.fullmatch(r"    (\w+) (?:<\|--|\*--) (\w+)", line)
        assert relation and {relation[1], relation[2]} <= declared, line
    assert not inside
    return declared


def test_class_diagram_mermaid_is_well_formed():
    mermaid = build_class_diagram(SOURCES)["mermaid"]
    assert _assert_valid_class_mermaid(mermaid) == {
        "C_Entity", "C_Cart", "C_Gateway", "C_OrderService",
    }
    assert "C_Entity <|-- C_Cart" in mermaid and "C_OrderService *-- C_Gateway" in mermaid


def test_class_diagram_filters_by_group_and_tests():
    assert "CheckoutHelper" in _names(build_class_diagram(SOURCES, include_tests=True)["classes"], "name")
    assert len(build_class_diagram(SOURCES, group="shop")["classes"]) == 4
    nothing = build_class_diagram(SOURCES, group="nothing")
    assert nothing["classes"] == [] and nothing["available_groups"] == ["shop"]
    assert nothing["mermaid"].startswith("classDiagram\n")


def test_large_class_diagram_is_capped_but_lists_every_class():
    source = "class Base:\n    pass\n" + "".join(
        f"\n\nclass C{n}(Base):\n    def __init__(self, a: dict[str, int], *b, c=';', **d):\n"
        f"        self.x = {{}}\n" for n in range(60)
    )
    result = build_class_diagram({"pkg/many.py": source})
    assert len(result["classes"]) == 61
    declared = _assert_valid_class_mermaid(result["mermaid"])
    assert len(declared) == MAX_DIAGRAM_CLASSES and "C_Base" in declared


# ── Sequence diagram ─────────────────────────────────────

def test_sequence_diagram_follows_calls_across_modules():
    result = build_sequence_diagram(SOURCES, "abc", symbol="checkout")
    assert result["selected_symbol"] == "checkout"
    assert [(s["caller_symbol"], s["callee_symbol"], s["call_line"]) for s in result["steps"]] == [
        ("checkout", "OrderService", 29),
        ("checkout", "OrderService.place", 29),
        ("OrderService.place", "Cart", 17),
        ("OrderService.place", "Gateway.charge", 18),
        ("Gateway.charge", "Cart.total", 11),
        ("Gateway.charge", "Gateway._send", 11),
        ("OrderService.place", "format_receipt", 19),
    ]
    assert [step["order"] for step in result["steps"]] == list(range(1, 8))
    charge = result["steps"][3]
    assert (charge["caller_file"], charge["callee_file"]) == (
        "src/shop/service.py", "src/shop/gateway.py",
    )
    assert (charge["callee_line_start"], charge["callee_line_end"]) == (9, 11)
    for step in result["steps"]:
        line = SOURCES[step["caller_file"]].splitlines()[step["call_line"] - 1]
        assert step["callee_symbol"].rpartition(".")[2] in line


def test_sequence_mermaid_declares_participants_and_one_message_per_step():
    result = build_sequence_diagram(SOURCES, symbol="checkout")
    lines = result["mermaid"].splitlines()
    assert lines[:2] == ["sequenceDiagram", "    autonumber"]
    participants = {
        match[1] for match in (re.fullmatch(r"    participant (\w+) as \S.*", l) for l in lines) if match
    }
    messages = [re.fullmatch(r"    (\w+)->>(\w+): ([^;#:<>{}]+)", line)
                for line in lines[2 + len(participants):]]
    assert all(messages) and len(messages) == len(result["steps"])
    assert {name for match in messages for name in (match[1], match[2])} == participants


def test_sequence_depth_and_default_entrypoint():
    assert len(build_sequence_diagram(SOURCES, symbol="checkout", max_depth=1)["steps"]) == 2
    default = build_sequence_diagram(SOURCES, symbol="")
    assert default["selected_symbol"] == default["available_entrypoints"][0]
    assert default["steps"] and len(default["available_entrypoints"]) <= 25
    for name in default["available_entrypoints"]:
        assert build_sequence_diagram(SOURCES, symbol=name)["selected_symbol"] == name


def test_sequence_of_a_class_a_leaf_and_an_unknown_symbol():
    assert build_sequence_diagram(SOURCES, symbol="OrderService")["selected_symbol"] == "OrderService.place"
    leaf = build_sequence_diagram(SOURCES, symbol="format_receipt")
    assert leaf["steps"] == [] and "Note over" in leaf["mermaid"]
    with pytest.raises(LookupError):
        build_sequence_diagram(SOURCES, symbol="nothing_here")


def test_recursive_calls_terminate():
    source = "def a(n):\n    b(n)\n    a(n)\n\n\ndef b(n):\n    a(n)\n"
    steps = build_sequence_diagram({"r.py": source}, symbol="a", max_depth=5)["steps"]
    assert [(s["caller_symbol"], s["callee_symbol"]) for s in steps] == [("a", "b"), ("b", "a")]


# ── Commits ──────────────────────────────────────────────

def test_commits_are_listed_newest_first(repo):
    root = Path(repo.working_tree_dir)
    _write(root, {"src/shop/extra.py": "A = 1\n", "src/shop/other.py": "B = 1\n"})
    sha = _commit(repo, "Add: extras | second")
    result = list_recent_commits(root)
    assert [c["message"] for c in result["commits"]] == ["Add: extras | second", "Initial commit"]
    latest = result["commits"][0]
    assert latest["sha"] == sha and sha.startswith(latest["short_sha"])
    assert (latest["author"], latest["files_changed"]) == ("RepoLens Test", 2)
    assert re.match(r"\d{4}-\d\d-\d\dT", latest["date"])
    assert result["commits"][1]["files_changed"] == len(SOURCES)
    assert result["has_uncommitted_changes"] is False
    assert len(list_recent_commits(root, limit=1)["commits"]) == 1

    _write(root, {"new.py": "C = 1\n"})
    assert list_recent_commits(root)["has_uncommitted_changes"] is True


def _shallow_clone(repo, target):
    url = Path(repo.working_tree_dir).as_uri()
    return git.Repo.clone_from(url, target, depth=1)


def test_shallow_and_detached_clone_has_history(repo, tmp_path):
    _write(Path(repo.working_tree_dir), {"src/shop/extra.py": "A = 1\n"})
    _commit(repo, "Second")
    with _shallow_clone(repo, tmp_path / "clone") as clone:
        clone.git.checkout("--detach")
        result = list_recent_commits(tmp_path / "clone")
    assert [c["message"] for c in result["commits"]] == ["Second"]
    assert result["commits"][0]["files_changed"] == len(SOURCES) + 1


def test_directories_without_history_list_no_commits(tmp_path):
    assert list_recent_commits(tmp_path)["commits"] == []
    assert list_recent_commits(tmp_path / "missing")["commits"] == []
    git.Repo.init(tmp_path / "empty").close()
    assert list_recent_commits(tmp_path / "empty")["commits"] == []


# ── Semantic diff ────────────────────────────────────────

CHANGED_SERVICE = SERVICE.replace(
    "def format_receipt(amount):", "def format_receipt(amount, currency=\"EUR\"):"
).replace("from typing import Optional\n", "from typing import Optional\n\nfrom .audit import record\n")
AUDIT = '"""Audit trail."""\n\n\ndef record(event):\n    """Remember an event."""\n    return event\n'


def _edit(root):
    """Add a module and an import, change a signature, remove a method."""
    _write(root, {
        "src/shop/service.py": CHANGED_SERVICE,
        "src/shop/audit.py": AUDIT,
        "src/shop/models.py": MODELS[: MODELS.index("    def total")].rstrip() + "\n",
    })


def _assert_edit(diff):
    assert diff["changed_files"] == [
        "src/shop/audit.py", "src/shop/models.py", "src/shop/service.py",
    ]
    assert diff["files_changed"] == 3
    assert [(c["symbol_name"], c["line_start"], c["line_end"]) for c in diff["added_symbols"]] == [
        ("record", 4, 6),
    ]
    assert [(c["symbol_name"], c["change_type"]) for c in diff["removed_symbols"]] == [
        ("Cart.total", "removed"),
    ]
    assert diff["removed_symbols"][0]["old_signature"] == "def total(self) -> int:"
    [modified] = diff["modified_symbols"]  # shifted lines alone are not a change
    assert modified["symbol_name"] == "format_receipt"
    assert modified["old_signature"] == "def format_receipt(amount):"
    assert modified["new_signature"] == "def format_receipt(amount, currency='EUR'):"
    assert (modified["line_start"], modified["line_end"]) == (24, 26)
    assert [(e["source"], e["target"], e["change_type"]) for e in diff["added_edges"]] == [
        ("src/shop/service.py", "src/shop/audit.py", "added"),
    ]
    assert diff["removed_edges"] == []
    assert {p["slug"] for p in diff["affected_pages"]} == {
        "shop/audit", "shop/models", "shop/service",
    }
    for text in ("## Summary", "### Signature changes", "### Dependency changes",
                 "- def format_receipt(amount):", "`OrderService.place`", "No test files changed."):
        assert text in diff["pr_markdown"]


def test_diff_of_two_commits(repo):
    root = Path(repo.working_tree_dir)
    first = repo.head.commit.hexsha
    _edit(root)
    second = _commit(repo, "Edit")
    diff = build_semantic_diff(root)  # a clean tree compares the last commit
    assert (diff["base_ref"], diff["head_ref"]) == ("HEAD~1", "HEAD")
    _assert_edit(diff)
    _assert_edit(build_semantic_diff(root, first, second))
    _assert_edit(build_semantic_diff(root, base_ref=first))
    _assert_edit(build_semantic_diff(root, head_ref=second[:10]))


def test_diff_of_the_working_tree_includes_untracked_files(repo):
    root = Path(repo.working_tree_dir)
    _edit(root)
    diff = build_semantic_diff(root)
    assert (diff["base_ref"], diff["head_ref"]) == ("HEAD", "WORKING")
    _assert_edit(diff)
    _assert_edit(build_semantic_diff(root, "HEAD"))
    _assert_edit(build_semantic_diff(root, "HEAD", "working"))


def test_diff_of_a_single_commit_clone_uses_the_empty_tree(repo, tmp_path):
    _write(Path(repo.working_tree_dir), {"src/shop/audit.py": AUDIT})
    _commit(repo, "Second")
    _shallow_clone(repo, tmp_path / "clone").close()
    for arguments in ((), ("HEAD~1", "HEAD"), (EMPTY_TREE, "HEAD")):
        diff = build_semantic_diff(tmp_path / "clone", *arguments)
        assert (diff["base_ref"], diff["head_ref"]) == (EMPTY_TREE, "HEAD")
        assert diff["files_changed"] == len(SOURCES) + 1
        assert {"OrderService.place", "record"} <= _names(diff["added_symbols"])
        assert diff["removed_symbols"] == diff["modified_symbols"] == []
        assert diff["added_edges"] and "an empty tree" in diff["pr_markdown"]


def test_diff_before_the_first_commit(tmp_path):
    git.Repo.init(tmp_path / "new").close()
    _write(tmp_path / "new", {"a.py": "def a():\n    pass\n"})
    diff = build_semantic_diff(tmp_path / "new")
    assert (diff["base_ref"], diff["head_ref"]) == (EMPTY_TREE, "WORKING")
    assert _names(diff["added_symbols"]) == {"a"}


def test_comments_docstrings_and_formatting_are_not_changes(repo):
    root = Path(repo.working_tree_dir)
    _write(root, {"src/shop/service.py": "# A comment\n\n" + SERVICE.replace(
        '"""Place an order with the default gateway."""', '"""Reworded."""'
    ).replace("Cart(1, items)", "Cart(\n            1,\n            items,\n        )")})
    diff = build_semantic_diff(root)
    assert diff["files_changed"] == 1
    assert diff["added_symbols"] == diff["removed_symbols"] == diff["modified_symbols"] == []


def test_a_syntax_error_is_not_reported_as_removals(repo):
    root = Path(repo.working_tree_dir)
    _write(root, {"src/shop/service.py": "def broken(:\n"})
    diff = build_semantic_diff(root)
    assert diff["removed_symbols"] == diff["removed_edges"] == []
    assert "### Not analysed" in diff["pr_markdown"]


def test_deleting_a_module_removes_edges_of_untouched_importers(repo):
    root = Path(repo.working_tree_dir)
    (root / "src/shop/gateway.py").unlink()
    diff = build_semantic_diff(root)
    assert diff["changed_files"] == ["src/shop/gateway.py"]
    assert ("src/shop/service.py", "src/shop/gateway.py") in {
        (edge["source"], edge["target"]) for edge in diff["removed_edges"]
    }
    assert [page["slug"] for page in diff["affected_pages"]] == ["shop/gateway"]


def test_unusable_refs_and_directories_are_reported(repo, tmp_path):
    root = Path(repo.working_tree_dir)
    for base, head in (("nope", None), ("--output=x", "HEAD"), ("WORKING", "HEAD")):
        with pytest.raises(UnknownRefError):
            build_semantic_diff(root, base, head)
    assert not (root / "x").exists()
    for path in (tmp_path, tmp_path / "missing"):
        with pytest.raises(GitUnavailableError):
            build_semantic_diff(path)


# ── API ──────────────────────────────────────────────────

def _client():
    app = FastAPI()
    app.include_router(wiki_api.router, prefix="/api/v1")
    return TestClient(app)


@pytest.fixture
def local(repo, tmp_path, monkeypatch):
    """A client over a local store holding the sample repository."""
    store = LocalWorkspaceStore(tmp_path / "workspace.db")
    repo_id = store.index_local_repo(repo.working_tree_dir, name="shop")["id"]
    monkeypatch.setattr(wiki_api, "get_local_store", lambda: store)
    with _client() as client:
        yield types.SimpleNamespace(
            client=client, base=f"/api/v1/repositories/{repo_id}", id=repo_id, store=store,
            root=Path(repo.working_tree_dir), sha=repo.head.commit.hexsha,
        )


@pytest.fixture
def database(tmp_path, monkeypatch):
    """A client over SQLAlchemy: a stored snapshot, a chunk-only and a busy repository."""
    path = (tmp_path / "app.db").as_posix()
    engine = create_engine(f"sqlite:///{path}")
    for model in (Repository, SourceFile, CodeChunk, Question):
        model.__table__.create(engine)
    with Session(engine) as session:
        session.add_all([
            Repository(id=1, name="shop", repo_url="https://github.com/o/shop", branch="main",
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
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{path}", poolclass=NullPool)

    async def override():
        async with AsyncSession(async_engine, expire_on_commit=False) as session:
            yield session

    monkeypatch.setattr(wiki_api, "get_local_store", lambda: None)
    client = _client()
    client.app.dependency_overrides[get_db] = override
    with client:
        yield types.SimpleNamespace(client=client, engine=engine)
    engine.dispose()


def _frames(response):
    """Parse a server-sent event stream into (event, data) pairs."""
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    frames = []
    for block in response.text.split("\n\n"):
        if block:
            event, data = block.split("\n")
            assert event.startswith("event: ") and data.startswith("data: ")
            frames.append((event[7:], json.loads(data[6:])))
    return frames


def _chat(client, base, question, **context):
    return _frames(client.post(f"{base}/chat/stream", json={"question": question, **context}))


def _answer(frames):
    return "".join(data["text"] for event, data in frames if event == "token")


def test_api_serves_the_wiki(local):
    body = local.client.get(f"{local.base}/wiki").json()
    assert (body["repository_id"], body["repository_name"]) == (local.id, "shop")
    assert body["commit_sha"] == local.sha and body["branch"] == "main"
    assert body["indexed_scope"]["uncommitted_files"] == 0
    page = local.client.get(f"{local.base}/wiki/pages/shop/service").json()
    assert page["slug"] == "shop/service"
    assert all(c["verified"] and c["commit_sha"] == local.sha for c in page["citations"])
    assert local.client.get(f"{local.base}/wiki/pages/shop/none").status_code == 404


def test_api_serves_diagrams(local):
    body = local.client.get(f"{local.base}/diagrams/class", params={"group": "shop"}).json()
    assert body["repository_id"] == local.id and len(body["classes"]) == 4
    url = f"{local.base}/diagrams/sequence"
    body = local.client.get(url, params={"symbol": "checkout", "max_depth": 1}).json()
    assert body["commit_sha"] == local.sha and len(body["steps"]) == 2
    assert local.client.get(url).json()["steps"]
    assert local.client.get(url, params={"symbol": "none"}).status_code == 404
    assert local.client.get(url, params={"max_depth": 6}).status_code == 422


def test_api_serves_commits_and_diff(local):
    body = local.client.get(f"{local.base}/commits").json()
    assert body["repository_id"] == local.id and len(body["commits"]) == 1
    _edit(local.root)
    body = local.client.get(f"{local.base}/diff").json()
    assert body["repository_id"] == local.id
    _assert_edit(body)
    response = local.client.get(f"{local.base}/diff", params={"base": "nope"})
    assert response.status_code == 400 and "nope" in response.json()["detail"]
    assert local.client.get(f"{local.base}/commits", params={"limit": 0}).status_code == 422


def test_api_reports_directories_without_git(local, tmp_path):
    _write(tmp_path / "plain", {"a.py": "def a():\n    pass\n"})
    repo_id = local.store.index_local_repo(tmp_path / "plain")["id"]
    base = f"/api/v1/repositories/{repo_id}"
    assert local.client.get(f"{base}/commits").json()["commits"] == []
    assert local.client.get(f"{base}/diff").status_code == 409


def test_api_searches(local):
    body = local.client.get(f"{local.base}/search", params={"q": "checkout", "limit": 5}).json()
    assert body["query"] == "checkout" and len(body["hits"]) == 5
    assert body["hits"][0]["title"] == "checkout"
    assert local.client.get(f"{local.base}/search", params={"q": ""}).status_code == 422


def test_chat_streams_a_grounded_answer_and_records_it(local):
    frames = _chat(local.client, local.base, "How does OrderService.place charge a cart?")
    events = [event for event, _ in frames]
    assert events[0] == "status" and events[-1] == "done"
    assert events.index("citations") < events.index("token")
    assert events.count("token") > 3 and set(events) == {"status", "citations", "token", "done"}

    citations = dict(frames)["citations"]["citations"]
    assert citations[0]["symbol_name"] == "OrderService.place"
    assert all(c["verified"] and c["commit_sha"] == local.sha for c in citations)
    done = frames[-1][1]
    assert done["answer"] == _answer(frames)
    assert "src/shop/service.py:L15-L19" in done["answer"]
    assert done["model_used"] == "extractive-evidence"
    assert done["unverified_references"] == []

    saved = local.store.list_questions(local.id)["questions"]
    assert [q["question_id"] for q in saved] == [done["question_id"]]
    assert saved[0]["answer"] == done["answer"]
    assert saved[0]["sources"][0]["file"] == "src/shop/service.py"


def test_chat_prefers_the_open_context(local):
    def first(question, **context):
        frames = _chat(local.client, local.base, question, **context)
        return dict(frames)["citations"]["citations"][0]

    vague = "What does this do?"
    assert first(vague, context_file="src/shop/models.py")["file_path"] == "src/shop/models.py"
    assert first(vague, context_symbol="Gateway.charge")["symbol_name"] == "Gateway.charge"
    assert first(vague, context_page="shop/gateway")["file_path"] == "src/shop/gateway.py"
    assert first(vague, context_file="../../etc/passwd")["verified"] is True  # ignored


def test_chat_uses_history_for_short_follow_ups(local):
    frames = _chat(local.client, local.base, "And why?", history=[
        {"role": "user", "content": "How does format_receipt render the amount?"},
        {"role": "assistant", "content": "It formats a string."},
    ])
    assert dict(frames)["citations"]["citations"][0]["symbol_name"] == "format_receipt"


@pytest.mark.parametrize("payload", [
    {}, {"question": "  "}, {"question": "x" * 8001},
    {"question": "ok", "history": [{"role": "system", "content": "x"}]},
])
def test_chat_rejects_invalid_requests(local, payload):
    assert local.client.post(f"{local.base}/chat/stream", json=payload).status_code == 422


class _FakeModels:
    """Streams scripted chunks per model; an exception in the script is raised."""

    def __init__(self, scripts):
        self.scripts, self.asked, self.prompts = scripts, [], []

    async def generate_content_stream(self, model, contents, config):
        self.asked.append(model)
        self.prompts.append(contents)
        script = self.scripts.get(model, [RuntimeError("404 NOT_FOUND")])
        if isinstance(script[0], Exception):
            raise script[0]

        async def chunks():
            for item in script:
                if isinstance(item, Exception):
                    raise item
                yield types.SimpleNamespace(text=item)

        return chunks()


@pytest.fixture
def gemini(monkeypatch):
    """Replace the Gemini SDK client. The key only has to look configured."""
    def install(scripts):
        models = _FakeModels(scripts)
        client = types.SimpleNamespace(aio=types.SimpleNamespace(models=models))
        monkeypatch.setenv("GEMINI_API_KEY", "test-key")
        monkeypatch.setattr(settings, "LLM_MODEL", "primary")
        monkeypatch.setattr(wiki_api.genai, "Client", lambda **options: client)
        return models
    return install


def test_chat_streams_from_the_first_model_that_answers(local, gemini):
    models = gemini({"gemini-3-flash-preview": [
        "It charges ", "the cart at `src/shop/service.py:L18`", None, " not `src/nope.py:L1-L2`.",
    ]})
    frames = _chat(local.client, local.base, "How is a cart charged?", history=[
        {"role": "user", "content": "Earlier question"},
    ])
    assert models.asked == ["primary", "gemini-3-flash-preview"]
    assert "18|         receipt = self.gateway.charge(cart)" in models.prompts[-1]
    assert "Earlier question" in models.prompts[-1]
    done = frames[-1][1]
    assert done["model_used"] == "gemini-3-flash-preview"
    assert done["answer"] == _answer(frames) == (
        "It charges the cart at `src/shop/service.py:L18` not `src/nope.py:L1-L2`."
    )
    narrow = next(c for c in done["citations"] if c["line_start"] == c["line_end"] == 18)
    assert narrow["verified"] and narrow["symbol_name"] == "OrderService.place"
    assert done["unverified_references"] == ["src/nope.py:L1-L2"]


def test_chat_falls_back_when_every_model_fails(local, gemini):
    models = gemini({})
    done = _chat(local.client, local.base, "How is a cart charged?")[-1][1]
    assert models.asked == [
        "primary", "gemini-3-flash-preview", "gemini-3.5-flash", "gemini-3.5-flash-lite",
    ]
    assert done["model_used"] == "extractive-evidence" and "### Closest match" in done["answer"]


def test_chat_does_not_retry_a_rejected_key(local, gemini):
    models = gemini({"primary": [RuntimeError("400 API_KEY_INVALID")]})
    assert _chat(local.client, local.base, "How is a cart charged?")[-1][0] == "done"
    assert models.asked == ["primary"]


def test_chat_keeps_a_partial_answer_when_a_model_stops(local, gemini):
    models = gemini({"primary": ["Half an answer", RuntimeError("503 UNAVAILABLE")]})
    frames = _chat(local.client, local.base, "How is a cart charged?")
    done = frames[-1][1]
    assert models.asked == ["primary"]
    assert done["answer"].startswith("Half an answer\n\n---") and "### Closest match" in done["answer"]
    assert done["answer"] == _answer(frames)
    assert done["model_used"] == "primary + extractive-evidence"


def test_chat_times_out_a_silent_model(local, gemini, monkeypatch):
    models = gemini({})

    async def hang(model, contents, config):
        await wiki_api.asyncio.sleep(30)

    models.generate_content_stream = hang
    monkeypatch.setattr(settings, "LLM_REQUEST_TIMEOUT_SECONDS", 0.02)
    done = _chat(local.client, local.base, "How is a cart charged?")[-1][1]
    assert done["model_used"] == "extractive-evidence"


def test_chat_reports_a_failure_after_the_stream_started(local, monkeypatch):
    def fail(*_):
        raise RuntimeError("internal detail")

    monkeypatch.setattr(wiki_api, "_gather_evidence", fail)
    event, data = _chat(local.client, local.base, "Anything?")[-1]
    assert event == "error" and "internal detail" not in data["message"]


ROUTES = [
    "wiki", "wiki/pages/shop", "diagrams/class", "diagrams/sequence", "commits", "diff", "search?q=a",
]


def test_unknown_repositories_are_404(local, database):
    for route in ROUTES:
        assert database.client.get(f"/api/v1/repositories/99/{route}").status_code == 404
    response = database.client.post("/api/v1/repositories/99/chat/stream", json={"question": "Why?"})
    assert response.status_code == 404


def test_unknown_local_repositories_are_404(local):
    for route in ROUTES:
        assert local.client.get(f"/api/v1/repositories/99/{route}").status_code == 404
    response = local.client.post("/api/v1/repositories/99/chat/stream", json={"question": "Why?"})
    assert response.status_code == 404


def test_database_serves_everything_but_history(database):
    client, base = database.client, "/api/v1/repositories/1"
    body = client.get(f"{base}/wiki").json()
    assert body["commit_sha"] == "a" * 40
    assert body["indexed_scope"]["skipped_files"] == 3
    assert "uncommitted_files" not in body["indexed_scope"]
    assert client.get(f"{base}/wiki/pages/shop/service").json()["citations"][0]["verified"] is True
    assert len(client.get(f"{base}/diagrams/class").json()["classes"]) == 4
    assert client.get(f"{base}/diagrams/sequence").json()["steps"]
    assert client.get(f"{base}/search", params={"q": "cart"}).json()["hits"]
    for route in ("commits", "diff"):
        response = client.get(f"{base}/{route}")
        assert response.status_code == 409 and "local workspace" in response.json()["detail"]
    assert client.get("/api/v1/repositories/3/wiki").status_code == 400


def test_database_chat_records_the_question(database):
    done = _chat(database.client, "/api/v1/repositories/1", "How is a cart charged?")[-1][1]
    with Session(database.engine) as session:
        saved = session.get(Question, done["question_id"])
        assert saved.answer_text == done["answer"] and saved.sources[0]["verified"] is True


def test_reconstructed_sources_are_never_verified(database):
    citations = dict(_chat(database.client, "/api/v1/repositories/2", "What is old?"))["citations"]
    assert citations["citations"] and not any(c["verified"] for c in citations["citations"])


def test_eval_results_are_served(local):
    response = local.client.get("/api/v1/eval/results")
    assert response.status_code == 200
    body = response.json()
    assert {"baseline", "evidence"} <= body["modes"].keys()
    assert body["dataset_info"]["total_questions"] == body["modes"]["evidence"]["overall"]["total_questions"]
    failure = body["modes"]["evidence"]["sample_failures"][0]
    assert re.match(r"[\w./-]+:L\d+-L\d+", failure["expected"])
    assert failure["type"] and isinstance(failure["top1_prediction"], str)


def test_missing_and_broken_eval_results(local, tmp_path, monkeypatch):
    monkeypatch.setattr(wiki_api, "EVAL_DIR", tmp_path / "eval")
    assert local.client.get("/api/v1/eval/results").status_code == 404
    _write(tmp_path / "eval", {"results.json": "{"})
    assert local.client.get("/api/v1/eval/results").status_code == 500


# ── TypeScript contract ──────────────────────────────────

def _interfaces():
    """Read the flat interfaces of api.ts as {name: {field: (optional, type)}}."""
    text = re.sub(r"/\*.*?\*/", "", TYPES.read_text(encoding="utf-8"), flags=re.S)
    return {
        match[1]: {
            name: (bool(optional), " ".join(kind.split()))
            for name, optional, kind in re.findall(r"^  (\w+)(\??): (.+?);$", match[2], re.M | re.S)
        }
        for match in re.finditer(r"^export interface (\w+) \{\n(.*?)^\}", text, re.M | re.S)
    }


def _check(value, kind, interfaces, where):
    """Assert that a JSON value has a TypeScript type."""
    options = [item.strip() for item in re.split(r"\s\|\s", kind)]
    if value is None:
        assert "null" in options, f"{where} is null but declared {kind}"
        return
    kind = next(item for item in options if item != "null")
    record = re.fullmatch(r"Record<string, (.+)>", kind, re.S)
    if kind.endswith("[]"):
        assert isinstance(value, list), where
        for number, item in enumerate(value):
            _check(item, kind[:-2], interfaces, f"{where}[{number}]")
    elif record:
        assert isinstance(value, dict), where
        for key, item in value.items():
            _check(item, record[1], interfaces, f"{where}.{key}")
    elif kind in interfaces:
        for field, (optional, declared) in interfaces[kind].items():
            if field in value:
                _check(value[field], declared, interfaces, f"{where}.{field}")
            else:
                assert optional, f"{where}.{field} is missing"
    elif kind.startswith("{"):
        assert isinstance(value, dict), where
    else:
        expected = {"number": (int, float), "boolean": bool}.get(kind, str)
        assert isinstance(value, expected), f"{where} is not {kind}"
        assert kind != "number" or not isinstance(value, bool), where


@pytest.mark.skipif(not TYPES.is_file(), reason="the web client is not checked out")
def test_responses_match_the_typescript_contract(local):
    interfaces = _interfaces()
    _edit(local.root)
    for route, kind in (
        ("wiki", "WikiOverviewResponse"), ("wiki/pages/shop/service", "WikiPageDetail"),
        ("wiki/pages/docs", "WikiPageDetail"), ("diagrams/class", "ClassDiagramResponse"),
        ("diagrams/sequence", "SequenceDiagramResponse"), ("commits", "CommitListResponse"),
        ("diff", "SemanticDiffResponse"), ("search?q=cart", "GlobalSearchResponse"),
    ):
        response = local.client.get(f"{local.base}/{route}")
        assert response.status_code == 200 and len(interfaces[kind]) > 2
        _check(response.json(), kind, interfaces, route)
    _check(local.client.get("/api/v1/eval/results").json(), "EvalResultsPayload", interfaces, "eval")
    for citation in dict(_chat(local.client, local.base, "How is a cart charged?"))["citations"]["citations"]:
        _check(citation, "CitationRef", interfaces, "citation")


def test_git_diff_never_writes_to_the_repository(repo):
    root = Path(repo.working_tree_dir)
    _edit(root)
    before = repo.git.status("--porcelain")
    build_semantic_diff(root)
    list_recent_commits(root)
    assert repo.git.status("--porcelain") == before
    assert git_diff.WORKING == "WORKING"
