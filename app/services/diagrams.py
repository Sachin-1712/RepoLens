"""
Class and sequence diagrams drawn from the AST.

Both diagrams show only relations the code index resolved to definitions in the
repository. The Mermaid text is capped so it always renders; the structured
``classes``, ``relations`` and ``steps`` next to it carry the cited lines.
"""

import ast
import re
from collections import Counter
from pathlib import PurePosixPath
from typing import Any, Dict, List, Optional, Set, Tuple

from app.services.architecture import _group
from app.services.wiki import (
    CallSite,
    CodeIndex,
    Definition,
    count_of,
    get_code_index,
    mermaid_dunder,
    mermaid_id,
    mermaid_label,
    module_name,
)

MAX_DIAGRAM_CLASSES = 18
MAX_DIAGRAM_ATTRIBUTES = 6
MAX_DIAGRAM_METHODS = 8
MAX_ENTRYPOINTS = 25
MAX_SEQUENCE_STEPS = 28


# ── Class diagram ────────────────────────────────────────

def _in_group(path: str, group: str) -> bool:
    """Whether a file belongs to a group or to a package nested in it."""
    own = _group(path)
    return own == group or own.startswith(f"{group}/")


def _class_info(index: CodeIndex, cls: Definition) -> Dict[str, Any]:
    """Describe a class in the shape of ``ClassNodeInfo``."""
    return {
        "name": cls.name,
        "qualified_name": cls.qualified_name,
        "file_path": cls.file_path,
        "group": _group(cls.file_path),
        "line_start": cls.line_start,
        "line_end": cls.line_end,
        "bases": [ast.unparse(base) for base in cls.node.bases],
        "attributes": list(index.attribute_types(cls)),
        "methods": [
            {
                "name": method.name,
                "signature": method.signature,
                "line_start": method.line_start,
                "line_end": method.line_end,
                "docstring": method.docstring,
            }
            for method in index.methods(cls)
        ],
        "docstring": cls.docstring,
    }


def _class_relations(
    index: CodeIndex, classes: List[Definition]
) -> List[Tuple[Definition, Definition, str]]:
    """Return (class, related class, kind) for every relation inside the scope."""
    scope = set(classes)
    relations = []
    for cls in classes:
        bases = [base for base in index.bases(cls) if base in scope]
        relations += [(cls, base, "inherits") for base in dict.fromkeys(bases)]
        parts = (v.target for v in index.attribute_types(cls).values() if v is not None)
        relations += [
            (cls, part, "composes") for part in dict.fromkeys(parts)
            if part in scope and part is not cls and part not in bases
        ]
    return relations


def _visibility(name: str) -> str:
    return "-" if name.startswith("_") and not name.endswith("__") else "+"


def _member(name: str) -> str:
    """Return a name that is safe in a class body."""
    return mermaid_dunder(re.sub(r"[^A-Za-z0-9_]", "", name))


def _method_line(method: Definition) -> str:
    """Render a method with its parameter names; types would need escaping."""
    head = f"{_visibility(method.name)}{_member(method.name)}"
    if method.is_property:
        return head
    arguments = method.node.args
    positional = [item.arg for item in (*arguments.posonlyargs, *arguments.args)]
    if positional and "staticmethod" not in method.decorators:
        positional = positional[1:]
    names = [*positional, *(item.arg for item in arguments.kwonlyargs)]
    names += [item.arg for item in (arguments.vararg, arguments.kwarg) if item is not None]
    shown = ", ".join(_member(name) for name in names[:4]) + (", …" if len(names) > 4 else "")
    return f"{head}({shown})"


def _public_first(names: List[Any], key=lambda item: item) -> List[Any]:
    return sorted(names, key=lambda item: key(item).startswith("_"))


def _class_mermaid(
    index: CodeIndex,
    classes: List[Definition],
    relations: List[Tuple[Definition, Definition, str]],
) -> str:
    if not classes:
        return 'classDiagram\n    note "No classes found in this scope"'
    degree: Counter = Counter()
    for source, target, kind in relations:
        degree[source] += 1 if kind == "inherits" else 2
        degree[target] += 1 if kind == "inherits" else 2

    def weight(cls: Definition) -> float:
        # One popular base with many small subclasses must not fill the diagram.
        return min(degree[cls], 8) * 2 + max(index.score(cls), 0) * 2 + min(
            len(index.methods(cls)), 15
        )

    ranked = sorted(classes, key=lambda c: (-weight(c), c.file_path, c.line_start))
    shown = ranked[:MAX_DIAGRAM_CLASSES]
    used: Set[str] = set()
    ids = {cls: mermaid_id(cls.qualified_name, used, "C") for cls in shown}
    names = Counter(cls.qualified_name for cls in shown)
    lines = ["classDiagram", "    direction TB"]
    for cls in shown:
        label = cls.qualified_name
        if names[label] > 1:
            label += f" ({module_name(cls.file_path)})"
        attributes = _public_first(list(index.attribute_types(cls)))
        methods = _public_first(index.methods(cls), key=lambda method: method.name)
        members = [
            f"{_visibility(name)}{_member(name)}" for name in attributes[:MAX_DIAGRAM_ATTRIBUTES]
        ]
        members += [_method_line(method) for method in methods[:MAX_DIAGRAM_METHODS]]
        hidden = [
            count_of(len(items) - limit, noun)
            for items, limit, noun in (
                (attributes, MAX_DIAGRAM_ATTRIBUTES, "attribute"),
                (methods, MAX_DIAGRAM_METHODS, "method"),
            ) if len(items) > limit
        ]
        if hidden:
            members.append(f"… {' and '.join(hidden)} more")
        head = f'    class {ids[cls]}["{mermaid_label(label)}"]'
        if members:
            lines += [f"{head} {{", *(f"        {member}" for member in members), "    }"]
        else:
            lines.append(head)  # some renderers reject an empty body
    for source, target, kind in relations:
        if source in ids and target in ids:
            lines.append(
                f"    {ids[target]} <|-- {ids[source]}" if kind == "inherits"
                else f"    {ids[source]} *-- {ids[target]}"
            )
    return "\n".join(lines)


def build_class_diagram(
    source_files: Dict[str, str],
    commit_sha: Optional[str] = None,
    group: Optional[str] = None,
    include_tests: bool = False,
) -> Dict[str, Any]:
    """
    Describe the Python classes of a snapshot as a ``ClassDiagramResponse``.

    ``group`` limits the scope to a package and the packages inside it. The
    diagram draws the most connected classes; ``classes`` lists all of them.
    """
    index = get_code_index(source_files)
    categories = {"core", "tests"} if include_tests else {"core"}
    everything = [
        symbol for path, symbols in index.file_symbols.items()
        if index.categories[path] in categories
        for symbol in symbols if symbol.kind == "class"
    ]
    group = (group or "").strip().strip("/")
    classes = [c for c in everything if not group or _in_group(c.file_path, group)]
    relations = _class_relations(index, classes)
    return {
        "repository_id": 0,
        "commit_sha": commit_sha,
        "mermaid": _class_mermaid(index, classes, relations),
        "available_groups": sorted({_group(cls.file_path) for cls in everything}),
        "classes": [_class_info(index, cls) for cls in classes],
        "relations": [
            {"source": source.qualified_name, "target": target.qualified_name, "kind": kind}
            for source, target, kind in relations
        ],
    }


# ── Sequence diagram ─────────────────────────────────────

def _participant(symbol: Definition) -> Tuple[str, str]:
    """Return the (file, name) that takes part: a class, or a module for functions."""
    owner = symbol
    while owner.kind != "class" and owner.parent is not None:
        owner = owner.parent
    if owner.kind == "class":
        return owner.file_path, owner.qualified_name
    path = PurePosixPath(symbol.file_path)
    name = f"{path.parent.name}/{path.name}" if path.name == "__init__.py" else path.name
    return symbol.file_path, name


def _sequence_mermaid(root: Definition, steps: List[CallSite]) -> str:
    used: Set[str] = set()
    ids: Dict[Tuple[str, str], str] = {}
    taken: Set[str] = set()
    lines = ["sequenceDiagram", "    autonumber"]
    for symbol in [root, *(s for step in steps for s in (step.caller, step.callee))]:
        participant = _participant(symbol)
        if participant not in ids:
            ids[participant] = mermaid_id(participant[1], used, "P")
            label = participant[1]
            if label in taken:
                label += f" ({module_name(participant[0])})"
            taken.add(label)
            lines.append(f"    participant {ids[participant]} as {_message(label)}")
    start = ids[_participant(root)]
    if not steps:
        lines.append(f"    Note over {start}: {_message(root.name)} makes no calls that resolve "
                     "inside this repository")
    for step in steps:
        source, target = ids[_participant(step.caller)], ids[_participant(step.callee)]
        text = f"new {step.text}" if step.callee.kind == "class" else step.text
        lines.append(f"    {source}->>{target}: {_message(text)}")
    return "\n".join(lines)


def _message(text: str) -> str:
    """Keep only characters that mean nothing to the sequence diagram grammar."""
    text = re.sub(r"[\"'`]", "", text)
    text = " ".join(re.sub(r"[^\w\s()\[\].,=*/+…-]", " ", text).split())
    return text[:55].rstrip() + "…" if len(text) > 56 else text


def _most_connected(index: CodeIndex, symbol: Definition) -> Definition:
    """Stand in a class by the method whose calls say most about it."""
    if symbol.kind != "class":
        return symbol
    methods = [method for method in index.ranked(index.methods(symbol)) if index.calls_from(method)]
    public = [method for method in methods if not method.name.startswith("_")]
    return next(iter(public or methods), symbol)


def build_sequence_diagram(
    source_files: Dict[str, str],
    commit_sha: Optional[str] = None,
    symbol: Optional[str] = None,
    max_depth: int = 3,
) -> Dict[str, Any]:
    """
    Trace the calls a function makes, as a ``SequenceDiagramResponse``.

    Without a symbol the most valuable entry point is traced. A class is traced
    from its most connected method. Raises LookupError for an unknown symbol.
    """
    index = get_code_index(source_files)
    entries = index.entry_points(MAX_ENTRYPOINTS, callables_only=True)
    names = [index.unique_name(entry) for entry in entries]
    if symbol and symbol.strip():
        root = index.find_symbol(symbol)
        if root is None:
            raise LookupError(f"Symbol not found: {symbol}")
        root = _most_connected(index, root)
    elif entries:
        root = entries[0]
    else:
        return {
            "repository_id": 0,
            "commit_sha": commit_sha,
            "selected_symbol": "",
            "available_entrypoints": [],
            "mermaid": "sequenceDiagram\n    participant P_none as Repository\n"
                       "    Note over P_none: No internal Python calls to trace",
            "steps": [],
        }
    steps = index.trace(root, max(1, max_depth), MAX_SEQUENCE_STEPS)
    return {
        "repository_id": 0,
        "commit_sha": commit_sha,
        "selected_symbol": index.unique_name(root),
        "available_entrypoints": names,
        "mermaid": _sequence_mermaid(root, steps),
        "steps": [
            {
                "order": order,
                "caller_symbol": step.caller.qualified_name,
                "caller_file": step.file_path,
                "call_line": step.line,
                "callee_symbol": step.callee.qualified_name,
                "callee_file": step.callee.file_path,
                "callee_line_start": step.callee.line_start,
                "callee_line_end": step.callee.line_end,
                "label": step.text,
            }
            for order, step in enumerate(steps, 1)
        ],
    }
