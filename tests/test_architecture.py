"""AST docs and the import graph."""

import pytest

from app.services.architecture import build_architecture_graph, build_repository_docs


def edges(sources):
    return {
        (edge["source"], edge["target"]): (edge["line_number"], edge["statement"])
        for edge in build_architecture_graph(sources)["edges"]
    }


# ── Docs ─────────────────────────────────────────────────

def test_docs_describe_modules_scope_and_symbols():
    source = (
        '"""Module doc."""\n\n\n'
        "class Outer:\n"
        '    """Outer doc."""\n\n'
        "    @staticmethod\n"
        "    def make(value: int) -> int:\n"
        '        """Make it."""\n'
        "        def helper():\n"
        "            return value\n"
        "        return helper()\n"
    )
    docs = build_repository_docs(
        {"pkg/mod.py": source, "README.md": "# Title\n"}, commit_sha="abc", skipped_files=4
    )

    assert docs["commit_sha"] == "abc"
    assert docs["indexed_scope"] == {
        "indexed_files": 2,
        "skipped_files": 4,
        "total_lines": 13,
        "languages": {
            "markdown": {"files": 1, "lines": 1, "percentage": 7.7},
            "python": {"files": 1, "lines": 12, "percentage": 92.3},
        },
    }
    readme, module = docs["modules"]
    assert (readme["file_path"], readme["language"], readme["symbols"]) == (
        "README.md", "markdown", []
    )
    assert (module["module_docstring"], module["line_count"]) == ("Module doc.", 12)
    assert [
        (symbol["qualified_name"], symbol["kind"], symbol["line_start"], symbol["line_end"])
        for symbol in module["symbols"]
    ] == [
        ("Outer", "class", 4, 12),
        ("Outer.make", "method", 7, 12),
        ("Outer.make.helper", "function", 10, 11),
    ]
    assert module["symbols"][1] == {
        "name": "make",
        "qualified_name": "Outer.make",
        "kind": "method",
        "signature": "def make(value: int) -> int:",
        "docstring": "Make it.",
        "line_start": 7,
        "line_end": 12,
        "parent_symbol": "Outer",
    }


def test_docs_survive_empty_and_invalid_files():
    modules = build_repository_docs({"empty.py": "", "bad.py": "def ("})["modules"]
    assert [(m["file_path"], m["line_count"], m["symbols"]) for m in modules] == [
        ("bad.py", 1, []), ("empty.py", 0, []),
    ]
    assert build_repository_docs({})["indexed_scope"]["total_lines"] == 0


# ── Python imports ───────────────────────────────────────

def test_import_forms_resolve_to_files_and_lines():
    sources = {
        "src/pkg/__init__.py": "",
        "src/pkg/core.py": (
            "import os\n"
            "import pkg.utils as u\n"
            "from . import models\n"
            "from .sub import thing\n"
            "from .sub.deep import (\n    a,\n    b,\n)\n"
            "import requests\n"
        ),
        "src/pkg/utils.py": "",
        "src/pkg/models.py": "def f():\n    from pkg.core import x\n",
        "src/pkg/sub/__init__.py": "",
        "src/pkg/sub/deep.py": "from ..utils import y\nfrom .... import nowhere\n",
        "tests/test_core.py": "from pkg import core, VERSION\n",
    }
    assert edges(sources) == {
        ("src/pkg/core.py", "src/pkg/utils.py"): (2, "import pkg.utils as u"),
        ("src/pkg/core.py", "src/pkg/models.py"): (3, "from . import models"),
        ("src/pkg/core.py", "src/pkg/sub/__init__.py"): (4, "from .sub import thing"),
        ("src/pkg/core.py", "src/pkg/sub/deep.py"): (5, "from .sub.deep import ( a, b, )"),
        ("src/pkg/models.py", "src/pkg/core.py"): (2, "from pkg.core import x"),
        ("src/pkg/sub/deep.py", "src/pkg/utils.py"): (1, "from ..utils import y"),
        ("tests/test_core.py", "src/pkg/core.py"): (1, "from pkg import core, VERSION"),
        ("tests/test_core.py", "src/pkg/__init__.py"): (1, "from pkg import core, VERSION"),
    }


def test_repeated_imports_are_cited_once_at_the_first_line():
    assert edges({"a.py": "import b\n\ndef f():\n    import b\n", "b.py": ""}) == {
        ("a.py", "b.py"): (1, "import b"),
    }


def test_standard_library_names_are_not_mistaken_for_package_modules():
    sources = {
        "pkg/__init__.py": "",
        "pkg/json.py": "",
        "pkg/main.py": "import json\n",
        "pkg/relative.py": "from . import json\n",
    }
    assert ("pkg/main.py", "pkg/json.py") not in edges(sources)
    assert ("pkg/relative.py", "pkg/json.py") in edges(sources)


def test_scripts_and_namespace_packages_resolve():
    assert set(edges({
        "tools/run.py": "import helper\n",
        "tools/helper.py": "",
        "backend/app/db.py": "",
        "backend/app/main.py": "from app.db import connect\nfrom app import db\n",
    })) == {("tools/run.py", "tools/helper.py"), ("backend/app/main.py", "backend/app/db.py")}


# ── JavaScript and TypeScript imports ────────────────────

@pytest.mark.parametrize("statement, target", [
    ("import {a} from './util';", "web/util.ts"),
    ("import './util.js';", "web/util.ts"),
    ('import type {A} from "./util";', "web/util.ts"),
    ("export * from './ui';", "web/ui/index.tsx"),
    ("const x = require('../shared');", "shared.js"),
    ("const page = () => import('./ui');", "web/ui/index.tsx"),
])
def test_javascript_imports(statement, target):
    sources = {
        "web/main.ts": f"// entry\n{statement}\n",
        "web/util.ts": "",
        "web/ui/index.tsx": "",
        "shared.js": "",
    }
    assert edges(sources) == {("web/main.ts", target): (2, statement)}


def test_javascript_ignores_packages_comments_and_escapes():
    sources = {
        "main.js": "import React from 'react';\n// import './util';\nimport '../../util';\n",
        "util.js": "",
    }
    assert edges(sources) == {}


def test_multiline_javascript_import_is_cited_where_it_starts():
    sources = {"a.js": "let x = 1;\nimport {\n  one,\n  two\n} from './b';\n", "b.js": ""}
    assert edges(sources) == {("a.js", "b.js"): (2, "import { one, two } from './b';")}


def test_string_exports_are_not_imports():
    assert edges({"a.js": "export const path = './b';\nexport default './b';\n", "b.js": ""}) == {}


# ── Graph ────────────────────────────────────────────────

def test_graph_nodes_degrees_and_summary():
    graph = build_architecture_graph({
        "src/pkg/__init__.py": "",
        "src/pkg/a.py": "from pkg import b, c\n\ndef f():\n    pass\n",
        "src/pkg/b.py": "from . import c\n",
        "src/pkg/c.py": "",
        "setup.py": "",
        "README.md": "import pkg\n",
    }, commit_sha="abc")
    nodes = {node["id"]: node for node in graph["nodes"]}

    assert graph["commit_sha"] == "abc"
    assert "README.md" not in nodes
    assert nodes["src/pkg/a.py"] == {
        "id": "src/pkg/a.py",
        "label": "a.py",
        "group": "pkg",
        "language": "python",
        "line_count": 4,
        "symbol_count": 1,
        "in_degree": 0,
        "out_degree": 2,
    }
    assert (nodes["src/pkg/c.py"]["in_degree"], nodes["src/pkg/c.py"]["out_degree"]) == (2, 0)
    assert graph["summary"] == {"node_count": 5, "edge_count": 3, "groups": ["(root)", "pkg"]}


def test_empty_graph():
    assert build_architecture_graph({})["summary"] == {
        "node_count": 0, "edge_count": 0, "groups": []
    }
