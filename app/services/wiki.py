"""
Code wiki – pages, entry points and search derived directly from indexed source.

Every statement the wiki makes comes from a docstring, the README, the import
graph, or a call the AST resolves to a definition inside the repository. Calls
that cannot be resolved statically are left out instead of being guessed, and
every citation is checked against the stored file before it is returned.
"""

import ast
import hashlib
import re
import threading
from collections import OrderedDict, defaultdict, deque
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import PurePosixPath
from typing import Any, Dict, Iterable, Iterator, List, NamedTuple, Optional, Sequence, Set, Tuple

from app.services.architecture import (
    JS_LANGUAGES,
    NON_CODE_LANGUAGES,
    _group,
    _js_imports,
    _python_imports,
    _PythonResolver,
    build_indexed_scope,
)
from app.services.chunking import ChunkingService, CodeChunkData, _signature, parse_python
from app.services.evidence import normalize_repo_path, split_source_lines, verify_citation_span
from app.services.retrieval import STOP_WORDS, EvidenceRetriever, chunk_sources, tokenize_code

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
Key = Tuple[str, str]  # (file path, qualified name)

MAX_CALL_REFS = 12
MAX_MODULE_PAGES = 150
MAX_KEY_SYMBOLS = 24


# ── File classification ──────────────────────────────────

TEST_PATH = re.compile(
    r"(?:^|/)(?:tests?|__tests__|e2e|spec)/"
    r"|(?:^|/)(?:test_[^/]*|[^/]*_test|conftest|[^/]+\.(?:test|spec))\.\w+$", re.I
)
CONFIG_PATH = re.compile(
    r"(?:^|/)\.[^/]+(?:/|$)"  # .github/, .devcontainer/, .eslintrc.js
    r"|^(?:scripts?|bin|alembic|migrations|benchmarks?|requirements)/"
    r"|(?:^|/)(?:licen[cs]e|copying|notice|authors|codeowners|maintainers)[^/]*$"
    r"|(?:^|/)(?:setup|noxfile|fabfile)\.py$"
    r"|(?:^|/)(?:requirements|constraints)[^/]*\.txt$|(?:^|/)CMakeLists\.txt$"
    r"|(?:^|/)[^/]+\.(?:config|conf)\.[jt]sx?$|(?:^|/)(?:gulpfile|gruntfile)\.[jt]s$", re.I
)
DOCS_PATH = re.compile(
    r"(?:^|/)(?:docs?|documentation|examples?|tutorials?|samples?)/|(?:^|/)readme[^/]*$", re.I
)


def classify_file(path: str) -> str:
    """Tell product code ("core") from "tests", "docs", and project "config"."""
    path = normalize_repo_path(path)
    if CONFIG_PATH.search(path):
        return "config"
    if TEST_PATH.search(path):
        return "tests"
    if DOCS_PATH.search(path) or not is_code(path):
        return "docs"
    return "core"


def is_code(path: str) -> bool:
    return ChunkingService.detect_language(path) not in NON_CODE_LANGUAGES


# ── Text helpers ─────────────────────────────────────────

_UNDERLINE = re.compile(r"^\s*([=~\-^\"'*+#`])\1{2,}\s*$")
_NOT_PROSE = ("#", "<", "|", "![", "..", ">>>", "$", ":", "- ", "* ", "+ ")
_LINK_START = re.compile(r"\[[^\]!]+\](?!:)")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z`])")


def _shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    text = text[:limit].rsplit(" ", 1)[0].rstrip(",;:.")
    if text.count("`") % 2:
        text += "`"  # never leave an inline code span open
    return text + "…"


def _inline(text: str) -> str:
    """Turn reStructuredText or Markdown prose into one plain Markdown line."""
    text = re.sub(r":[\w:+-]+:`~?([^`<]+?)(?:\s*<[^`]*>)?`", r"`\1`", text)
    text = re.sub(r"`([^`<]+?)\s*<[^`>]+>`_+", r"\1", text)
    text = text.replace("``", "`")
    text = re.sub(r"!\[[^\]]*\](?:\([^)]*\)|\[[^\]]*\])", "", text)
    text = re.sub(r"\[([^\]]+)\](?:\([^)]*\)|\[[^\]]*\])", r"\1", text)
    text = re.sub(r"\[([A-Z][^\]]*)\]", r"\1", text)  # [WSGI] with its target elsewhere
    text = re.sub(r"</?[A-Za-z][^>]*>", "", text)
    return " ".join(text.replace("**", "").split())


def _paragraphs(text: str) -> Iterator[Tuple[str, int, int]]:
    """Yield prose paragraphs with their 1-based first and last line."""
    block: List[str] = []
    first, fenced = 0, False
    for number, line in enumerate([*(split_source_lines(text) if text else []), ""], 1):
        stripped = line.strip()
        if stripped.startswith("```"):
            fenced = not fenced
            stripped = ""
        elif _UNDERLINE.match(line):
            block = block[:-1]  # the line above was a heading
            stripped = ""
        if stripped and not fenced:
            if not block:
                first = number
            block.append(line)
            continue
        if block:
            head = block[0].strip()
            prose = _LINK_START.match(head) if head.startswith("[") else (
                not head.startswith(_NOT_PROSE)
            )
            if prose and not block[0].startswith(("    ", "\t")):
                yield " ".join(part.strip() for part in block), first, number - 1
        block = []


def describe_docstring(docstring: Optional[str], limit: int = 260) -> str:
    """Return the first descriptive sentences of a docstring, without its title."""
    for text, _, _ in _paragraphs(docstring or ""):
        text = _inline(text)
        if " " not in text:
            continue  # a bare module name
        sentences = _SENTENCE_END.split(text)
        result = sentences[0]
        for sentence in sentences[1:]:
            if len(result) + len(sentence) > limit * 0.7:
                break
            result += " " + sentence
        return _shorten(result.rstrip(":").strip(), limit)
    return ""


def _sentence(text: str) -> str:
    """End a fragment with punctuation so fragments can be joined into prose."""
    return text if not text or text[-1] in ".!?…" else text + "."


def count_of(number: int, noun: str) -> str:
    """Render a count with its noun, e.g. "1 file" or "2 classes"."""
    if number != 1:
        if noun.endswith("y"):
            noun = noun[:-1] + "ies"
        else:
            noun += "es" if noun.endswith(("s", "x")) else "s"
    return f"{number:,} {noun}"


def _join_names(names: Sequence[str], limit: int = 4) -> str:
    shown = [f"`{name}`" for name in names[:limit]]
    if len(names) > limit:
        return f"{', '.join(shown)} and {len(names) - limit} more"
    return f"{', '.join(shown[:-1])} and {shown[-1]}" if len(shown) > 1 else "".join(shown)


# ── Mermaid helpers ──────────────────────────────────────

def mermaid_id(text: str, used: Set[str], prefix: str = "n") -> str:
    """Return a unique identifier that can never clash with a Mermaid keyword."""
    base = f"{prefix}_{re.sub(r'[^A-Za-z0-9]+', '_', text).strip('_') or 'x'}"
    candidate, number = base, 2
    while candidate in used:
        candidate, number = f"{base}_{number}", number + 1
    used.add(candidate)
    return candidate


def mermaid_dunder(text: str) -> str:
    """Stop Mermaid's Markdown labels from showing ``__init__`` as a bold "init"."""
    return text.replace("__", r"\_\_")


def mermaid_label(text: str, limit: int = 60) -> str:
    """Return text that is safe inside a quoted Mermaid label."""
    text = " ".join(re.sub(r"[\"`#;<>\\{}|]", " ", text).split())
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return mermaid_dunder(text) or " "


# ── Import edges ─────────────────────────────────────────

def import_edges(
    source_files: Dict[str, str], candidates: Optional[Iterable[str]] = None
) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """
    Return the first import behind each importer/imported pair.

    ``candidates`` restricts which importers are read; their targets are still
    resolved against every code file in the snapshot.
    """
    files = {path for path in source_files if is_code(path)}
    resolver = _PythonResolver(files)
    edges: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for path in sorted(files if candidates is None else files & set(candidates)):
        language = ChunkingService.detect_language(path)
        if language == "python":
            imports = _python_imports(path, source_files[path], resolver)
        elif language in JS_LANGUAGES:
            imports = _js_imports(path, source_files[path], files)
        else:
            continue
        for target, line_number, statement in imports:
            if target != path:
                edges.setdefault((path, target), {
                    "source": path,
                    "target": target,
                    "line_number": line_number,
                    "statement": statement,
                })
    return edges


# ── Symbols ──────────────────────────────────────────────

@dataclass(eq=False)
class Definition:
    """One class, function, or method, with the AST node that defines it."""

    name: str
    qualified_name: str
    kind: str  # class | function | method
    file_path: str
    line_start: int  # decorators included, like the code chunks
    line_end: int
    def_line: int
    signature: str
    docstring: Optional[str]
    parent: Optional["Definition"]
    node: ast.AST

    @property
    def key(self) -> Key:
        return self.file_path, self.qualified_name

    @property
    def is_nested(self) -> bool:
        """Whether the definition lives inside a function body."""
        parent = self.parent
        while parent is not None:
            if parent.kind != "class":
                return True
            parent = parent.parent
        return False

    @cached_property
    def decorators(self) -> List[str]:
        return [ast.unparse(item) for item in self.node.decorator_list]

    @cached_property
    def is_accessor(self) -> bool:
        """Whether this redefines a property's setter or deleter."""
        return any(name.endswith((".setter", ".deleter")) for name in self.decorators)

    @cached_property
    def is_property(self) -> bool:
        return self.is_accessor or any(
            name.partition("(")[0].rpartition(".")[2] in ("property", "cached_property")
            for name in self.decorators
        )


def collect_definitions(path: str, tree: ast.Module) -> List[Definition]:
    """
    List every definition in a module in source order, nested ones included.

    A name defined more than once is listed once. The last definition wins, as at
    run time, so an implementation replaces its overload stubs; a property is
    represented by its getter.
    """
    found: Dict[str, Definition] = {}

    def visit(node: ast.AST, parent: Optional[Definition]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.expr):
                continue
            if not isinstance(child, (*FUNCTIONS, ast.ClassDef)):
                visit(child, parent)
                continue
            if isinstance(child, ast.ClassDef):
                kind = "class"
            else:
                kind = "method" if parent is not None and parent.kind == "class" else "function"
            definition = Definition(
                name=child.name,
                qualified_name=f"{parent.qualified_name}.{child.name}" if parent else child.name,
                kind=kind,
                file_path=path,
                line_start=min([child.lineno, *(item.lineno for item in child.decorator_list)]),
                line_end=child.end_lineno or child.lineno,
                def_line=child.lineno,
                signature=_signature(child),
                docstring=ast.get_docstring(child),
                parent=parent,
                node=child,
            )
            if definition.qualified_name in found and definition.is_accessor:
                continue
            found[definition.qualified_name] = definition
            visit(child, definition)

    try:
        visit(tree, None)
    except RecursionError:  # pathological nesting; keep what was found
        pass
    # A replaced definition takes its members with it.
    alive = {id(symbol) for symbol in found.values()}
    kept = [s for s in found.values() if s.parent is None or id(s.parent) in alive]
    return sorted(kept, key=lambda symbol: (symbol.line_start, -symbol.line_end))


class CallSite(NamedTuple):
    """A call the AST resolves to a definition in the repository."""

    caller: Optional[Definition]  # None at module level
    file_path: str
    line: int
    callee: Definition
    text: str


class Value(NamedTuple):
    """What an expression statically refers to."""

    kind: str  # module | class | function | instance | super
    target: Any  # a file path for modules, otherwise a Definition


@dataclass(eq=False)
class _Module:
    path: str
    tree: ast.Module
    docstring: Optional[str]
    definitions: Dict[str, Definition] = field(default_factory=dict)
    # local name -> (target file, imported name), or (target file, None) for a module
    imports: Dict[str, Tuple[str, Optional[str]]] = field(default_factory=dict)
    stars: List[str] = field(default_factory=list)
    # name -> (value, annotation)
    variables: Dict[str, Tuple[Optional[ast.expr], Optional[ast.expr]]] = field(
        default_factory=dict
    )


@dataclass(eq=False)
class _Scope:
    module: _Module
    owner: Optional[Definition] = None  # the function whose body is evaluated
    parent: Optional["_Scope"] = None
    cls: Optional[Definition] = None
    names: Dict[str, Optional[Value]] = field(default_factory=dict)
    imports: Dict[str, Tuple[str, Optional[str]]] = field(default_factory=dict)


def _own_nodes(root: ast.AST) -> Iterator[ast.AST]:
    """
    Walk the code that runs in one scope, in evaluation order.

    Bodies of nested definitions belong to those definitions. Children come before
    their parent, so the calls in ``outer(inner())`` are met as they execute.
    """
    for child in ast.iter_child_nodes(root):
        if not isinstance(child, (*FUNCTIONS, ast.ClassDef)):
            yield from _own_nodes(child)
            yield child


# ── Code index ───────────────────────────────────────────

ENTRY_NAMES = frozenset(
    "main run cli create_app app handle serve start request execute dispatch process "
    "index build parse invoke launch".split()
)
ENTRY_DECORATOR = re.compile(
    r"(?:^|\.)(?:route|get|post|put|patch|delete|websocket|command|group|tool|task|"
    r"shared_task|on_event|callback)(?:\(|$)"
)
ERROR_NAME = re.compile(r"(?:Error|Exception|Warning|Exit|Abort)$")


class CodeIndex:
    """Definitions, imports, and statically resolved calls of one source snapshot."""

    def __init__(self, source_files: Dict[str, str]):
        self.sources = {normalize_repo_path(path): text for path, text in source_files.items()}
        self.categories = {path: classify_file(path) for path in self.sources}
        if "core" not in self.categories.values():
            # A repository made only of scripts or examples is about those.
            for path, category in self.categories.items():
                if category in ("config", "docs") and is_code(path) and not path.startswith("."):
                    self.categories[path] = "core"
        self.line_counts = {
            path: len(split_source_lines(text)) if text else 0
            for path, text in self.sources.items()
        }
        self.core_files = sorted(p for p, kind in self.categories.items() if kind == "core")
        self._code_files = {path for path in self.sources if is_code(path)}
        self._resolver = _PythonResolver(self._code_files)

        self.modules: Dict[str, _Module] = {}
        self.file_symbols: Dict[str, List[Definition]] = {}
        self.by_name: Dict[str, List[Definition]] = defaultdict(list)
        for path in sorted(self.sources):
            if ChunkingService.detect_language(path) == "python":
                tree = parse_python(self.sources[path])
                if tree is not None:
                    self._add_module(path, tree)

        self._scopes: Dict[Key, _Scope] = {}
        self._bases: Dict[Key, List[Definition]] = {}
        self._attributes: Dict[Key, Dict[str, Optional[Value]]] = {}
        self._scores: Dict[Key, float] = {}
        self._calls: Dict[Key, List[CallSite]] = defaultdict(list)
        self._callers: Dict[Key, List[CallSite]] = defaultdict(list)
        # Class facts are resolved up front so a shared index is only ever read.
        for symbols in self.file_symbols.values():
            for symbol in symbols:
                if symbol.kind == "class":
                    try:
                        self.bases(symbol)
                        self.attribute_types(symbol)
                    except RecursionError:
                        continue
        self._collect_calls()

    # ── Modules and names ────────────────────────────────

    def _add_module(self, path: str, tree: ast.Module) -> None:
        module = self.modules[path] = _Module(path, tree, ast.get_docstring(tree))
        symbols = self.file_symbols[path] = collect_definitions(path, tree)
        for symbol in symbols:
            module.definitions[symbol.qualified_name] = symbol
            self.by_name[symbol.qualified_name].append(symbol)
        try:
            for node in _own_nodes(tree):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    self._bind_import(path, node, module.imports, module.stars)
                elif isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            module.variables[target.id] = (node.value, None)
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    module.variables[node.target.id] = (node.value, node.annotation)
        except RecursionError:  # e.g. one enormous generated expression
            pass

    def _bind_import(
        self,
        path: str,
        node: ast.stmt,
        imports: Dict[str, Tuple[str, Optional[str]]],
        stars: Optional[List[str]] = None,
    ) -> None:
        for alias in node.names:
            if isinstance(node, ast.Import):
                # "import a.b" binds "a"; "import a.b as c" binds the submodule.
                name = alias.name if alias.asname else alias.name.partition(".")[0]
                single = ast.Import(names=[ast.alias(name=name)])
                target = next(self._resolver.targets(path, single), None)
                if target:
                    imports[alias.asname or name] = (target, None)
                continue
            single = ast.ImportFrom(module=node.module, names=[alias], level=node.level)
            target = next(self._resolver.targets(path, single), None)
            if target is None:
                continue
            if alias.name == "*":
                if stars is not None:
                    stars.append(target)
                continue
            parsed = PurePosixPath(target)
            stem = parsed.parent.name if parsed.name == "__init__.py" else parsed.stem
            # In "from .run import run" the name is a symbol of run.py, unless
            # "run" is a package holding another "run" module.
            same_name = (node.module or "").rpartition(".")[2] == alias.name
            is_module = stem == alias.name and (
                not same_name
                or (parsed.parent.name == alias.name and parsed.name != "__init__.py")
            )
            imports[alias.asname or alias.name] = (target, None if is_module else alias.name)

    def _binding(self, binding: Tuple[str, Optional[str]], depth: int) -> Optional[Value]:
        target, name = binding
        return Value("module", target) if name is None else self._lookup(target, name, depth + 1)

    def _lookup(self, path: str, name: str, depth: int = 0) -> Optional[Value]:
        """Resolve a module-level name, following re-exports."""
        module = self.modules.get(path)
        if module is None or depth > 8:
            return None
        definition = module.definitions.get(name)
        if definition is not None:
            return Value("class" if definition.kind == "class" else "function", definition)
        if name in module.imports:
            return self._binding(module.imports[name], depth)
        if name in module.variables:
            value, annotation = module.variables[name]
            cls = self._annotated_class(annotation, path, depth + 1)
            if cls is not None:
                return Value("instance", cls)
            return self._evaluate(value, _Scope(module), depth + 1)
        for target in module.stars:
            found = self._lookup(target, name, depth + 1)
            if found is not None:
                return found
        if path.endswith("__init__.py"):
            directory = path[: -len("__init__.py")]
            for candidate in (f"{directory}{name}/__init__.py", f"{directory}{name}.py"):
                if candidate in self._code_files:
                    return Value("module", candidate)
        return None

    def _annotated_class(
        self, annotation: Optional[ast.expr], path: str, depth: int = 0
    ) -> Optional[Definition]:
        """Return the repository class an annotation names, looking through Optional."""
        module = self.modules.get(path)
        if annotation is None or module is None or depth > 8:
            return None
        if isinstance(annotation, ast.Constant):
            if not isinstance(annotation.value, str):
                return None
            try:
                annotation = ast.parse(annotation.value.strip(), mode="eval").body
            except (SyntaxError, ValueError):
                return None
            return self._annotated_class(annotation, path, depth + 1)
        if isinstance(annotation, (ast.Name, ast.Attribute)):
            value = self._evaluate(annotation, _Scope(module), depth + 1)
            return value.target if value is not None and value.kind == "class" else None
        if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
            options = [annotation.left, annotation.right]
        elif isinstance(annotation, ast.Subscript):
            wrapper = ast.unparse(annotation.value).rpartition(".")[2]
            inner = annotation.slice
            options = inner.elts if isinstance(inner, ast.Tuple) else [inner]
            if wrapper == "Annotated":
                options = options[:1]
            elif wrapper not in ("Optional", "Union"):
                return None  # a container is not an instance of what it holds
        else:
            return None
        found = {
            cls.key: cls
            for cls in (self._annotated_class(item, path, depth + 1) for item in options) if cls
        }
        return next(iter(found.values())) if len(found) == 1 else None

    # ── Classes ──────────────────────────────────────────

    def bases(self, cls: Definition) -> List[Definition]:
        """Return the direct base classes defined in the repository."""
        known = self._bases.get(cls.key)
        if known is None:
            self._bases[cls.key] = []  # ends recursion between mutually defined names
            scope = _Scope(self.modules[cls.file_path])
            values = [self._evaluate(base, scope) for base in cls.node.bases]
            known = self._bases[cls.key] = [
                v.target for v in values if v and v.kind == "class" and v.target is not cls
            ]
        return known

    def _ancestry(self, cls: Definition) -> List[Definition]:
        order: List[Definition] = []
        queue = deque([cls])
        while queue and len(order) < 50:
            current = queue.popleft()
            if current not in order:
                order.append(current)
                queue.extend(self.bases(current))
        return order

    def _member(self, cls: Definition, name: str, above: bool = False) -> Optional[Value]:
        """Find a method or a typed attribute on a class or its bases."""
        ancestry = self._ancestry(cls)[1 if above else 0:]
        for owner in ancestry:
            member = self.modules[owner.file_path].definitions.get(f"{owner.qualified_name}.{name}")
            if member is not None:
                return Value("class" if member.kind == "class" else "function", member)
        for owner in ancestry:
            value = self.attribute_types(owner).get(name)
            if value is not None:
                return value
        return None

    def methods(self, cls: Definition) -> List[Definition]:
        return [
            symbol for symbol in self.file_symbols[cls.file_path]
            if symbol.parent is cls and symbol.kind == "method"
        ]

    def attribute_types(self, cls: Definition) -> Dict[str, Optional[Value]]:
        """Return every attribute a class assigns, with its type where one is evident."""
        known = self._attributes.get(cls.key)
        if known is not None:
            return known  # possibly still being filled, which ends any recursion
        attributes = self._attributes[cls.key] = {}

        def record(name: str, value: Optional[Value]) -> None:
            if value is not None and value.kind not in ("class", "instance"):
                value = None
            if attributes.get(name) is None:
                attributes[name] = value

        def typed(annotation: Optional[ast.expr], value: Optional[ast.expr],
                  scope: _Scope) -> Optional[Value]:
            annotated = self._annotated_class(annotation, cls.file_path)
            return Value("instance", annotated) if annotated else self._evaluate(value, scope)

        scope = _Scope(self.modules[cls.file_path], cls=cls)
        for node in cls.node.body:
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                record(node.target.id, typed(node.annotation, node.value, scope))
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and not target.id.startswith("__"):
                        record(target.id, self._evaluate(node.value, scope))
        for method in self.methods(cls):
            arguments = [*method.node.args.posonlyargs, *method.node.args.args]
            if not arguments or "staticmethod" in method.decorators:
                continue
            for node in _own_nodes(method.node):
                if isinstance(node, ast.Assign):
                    targets, annotation = node.targets, None
                elif isinstance(node, ast.AnnAssign):
                    targets, annotation = [node.target], node.annotation
                else:
                    continue
                for target in targets:
                    for item in target.elts if isinstance(target, ast.Tuple) else [target]:
                        if (
                            isinstance(item, ast.Attribute)
                            and isinstance(item.value, ast.Name)
                            and item.value.id == arguments[0].arg
                        ):
                            record(item.attr, typed(annotation, node.value, self._scope(method))
                                   if item is target else None)
        return attributes

    # ── Scopes and expressions ───────────────────────────

    def _scope(self, function: Definition) -> _Scope:
        """Infer what the local names of a function refer to."""
        scope = self._scopes.get(function.key)
        if scope is not None:
            return scope
        owner = function.parent
        parent = self._scope(owner) if owner is not None and owner.kind != "class" else None
        scope = self._scopes[function.key] = _Scope(
            self.modules[function.file_path], function, parent,
            owner if function.kind == "method" else parent.cls if parent else None,
        )
        arguments = function.node.args
        positional = [*arguments.posonlyargs, *arguments.args]
        for argument in (*positional, *arguments.kwonlyargs):
            cls = self._annotated_class(argument.annotation, function.file_path)
            scope.names[argument.arg] = Value("instance", cls) if cls else None
        for argument in (arguments.vararg, arguments.kwarg):
            if argument is not None:
                scope.names[argument.arg] = None
        if function.kind == "method" and positional and "staticmethod" not in function.decorators:
            is_class = "classmethod" in function.decorators or function.name == "__new__"
            scope.names[positional[0].arg] = Value("class" if is_class else "instance", owner)

        conflicting: Set[str] = set()

        def bind(target: Optional[ast.AST], value: Optional[Value]) -> None:
            if isinstance(target, ast.Name):
                current = scope.names.get(target.id)
                if value is not None and current is not None and value != current:
                    conflicting.add(target.id)  # two different types; trust neither
                scope.names[target.id] = (
                    None if target.id in conflicting else current or value
                )
            elif isinstance(target, (ast.Tuple, ast.List)):
                for item in target.elts:
                    bind(item, None)
            elif isinstance(target, ast.Starred):
                bind(target.value, None)

        for node in _own_nodes(function.node):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                self._bind_import(function.file_path, node, scope.imports)
            elif isinstance(node, ast.Assign):
                value = self._evaluate(node.value, scope)
                for target in node.targets:
                    bind(target, value)
            elif isinstance(node, ast.AnnAssign):
                cls = self._annotated_class(node.annotation, function.file_path)
                bind(node.target, Value("instance", cls) if cls
                     else self._evaluate(node.value, scope))
            elif isinstance(node, ast.NamedExpr):
                bind(node.target, self._evaluate(node.value, scope))
            elif isinstance(node, ast.withitem):
                # Bound here, not at the with statement, so its body sees the name.
                bind(node.optional_vars, self._evaluate(node.context_expr, scope))
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                bind(node.target, None)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                scope.names.setdefault(node.name, None)
        return scope

    def _evaluate(
        self, node: Optional[ast.AST], scope: _Scope, depth: int = 0
    ) -> Optional[Value]:
        """Resolve an expression to a repository definition, or None if unsure."""
        if node is None or depth > 12:
            return None
        if isinstance(node, ast.Name):
            current: Optional[_Scope] = scope
            while current is not None and current.owner is not None:
                nested = current.module.definitions.get(
                    f"{current.owner.qualified_name}.{node.id}"
                )
                if nested is not None:
                    return Value("class" if nested.kind == "class" else "function", nested)
                if node.id in current.imports:
                    return self._binding(current.imports[node.id], depth)
                if node.id in current.names:
                    return current.names[node.id]
                current = current.parent
            return self._lookup(scope.module.path, node.id, depth + 1)
        if isinstance(node, ast.Attribute):
            base = self._evaluate(node.value, scope, depth + 1)
            if base is None or base.kind == "function":
                return None
            if base.kind == "module":
                return self._lookup(base.target, node.attr, depth + 1)
            member = self._member(base.target, node.attr, above=base.kind == "super")
            if member is not None and member.kind == "function" and member.target.is_property:
                return self._returned(member.target, depth)
            return member
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "super" and scope.cls:
                return Value("super", scope.cls)
            callee = self._evaluate(node.func, scope, depth + 1)
            if callee is None:
                return None
            if callee.kind == "class":
                return Value("instance", callee.target)
            return self._returned(callee.target, depth) if callee.kind == "function" else None
        if isinstance(node, ast.Await):
            return self._evaluate(node.value, scope, depth + 1)
        if isinstance(node, (ast.BoolOp, ast.IfExp)):
            options = node.values if isinstance(node, ast.BoolOp) else [node.body, node.orelse]
            found = {v for v in (self._evaluate(o, scope, depth + 1) for o in options) if v}
            return found.pop() if len(found) == 1 else None
        return None

    def _returned(self, function: Definition, depth: int) -> Optional[Value]:
        cls = self._annotated_class(function.node.returns, function.file_path, depth + 1)
        return Value("instance", cls) if cls is not None else None

    # ── Calls ────────────────────────────────────────────

    def _collect_calls(self) -> None:
        for path in self.core_files:
            module = self.modules.get(path)
            if module is None:
                continue
            functions = [s for s in self.file_symbols[path] if s.kind != "class"]
            for caller in (None, *functions):
                try:
                    self._collect_from(
                        caller, self._scope(caller) if caller else _Scope(module), path
                    )
                except RecursionError:
                    continue  # generated code nested beyond what Python can walk

    def _collect_from(self, caller: Optional[Definition], scope: _Scope, path: str) -> None:
        for node in _own_nodes(caller.node if caller else scope.module.tree):
            if not isinstance(node, ast.Call):
                continue
            value = self._evaluate(node.func, scope)
            if value is None or value.kind not in ("class", "function"):
                continue
            callee = value.target
            if self.categories[callee.file_path] != "core":
                continue
            arguments = ", ".join([
                *(ast.unparse(item) for item in node.args),
                *(f"{k.arg}={ast.unparse(k.value)}" if k.arg else f"**{ast.unparse(k.value)}"
                  for k in node.keywords),
            ])
            site = CallSite(
                caller, path,
                node.func.end_lineno or node.lineno,  # a fluent chain starts lines above
                callee, f"{callee.name}({_shorten(' '.join(arguments.split()), 60)})",
            )
            if caller is not None:
                self._calls[caller.key].append(site)
            self._callers[callee.key].append(site)

    def calls_from(self, symbol: Definition) -> List[CallSite]:
        """Return the calls a function, or a class's constructor, makes in order."""
        key = symbol.key
        if symbol.kind == "class":
            key = (symbol.file_path, f"{symbol.qualified_name}.__init__")
        return self._calls.get(key, [])

    def calls_to(self, symbol: Definition) -> List[CallSite]:
        sites = self._callers.get(symbol.key, [])
        if symbol.name == "__init__" and symbol.parent is not None:
            sites = [*sites, *self._callers.get(symbol.parent.key, [])]
        return sites

    def caller_refs(self, symbol: Definition) -> List[Dict[str, Any]]:
        """Describe the core callers of a symbol, each cited at its first call."""
        refs: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for site in self.calls_to(symbol):
            if site.caller is symbol:
                continue
            name = site.caller.qualified_name if site.caller else "<module>"
            refs.setdefault((site.file_path, name), {
                "symbol_name": name, "file_path": site.file_path, "line_number": site.line,
            })
        return list(refs.values())[:MAX_CALL_REFS]

    def callee_refs(self, symbol: Definition) -> List[Dict[str, Any]]:
        """Describe what a symbol calls, each cited where the callee is defined."""
        refs: Dict[Key, Dict[str, Any]] = {}
        for member in self.methods(symbol) if symbol.kind == "class" else [symbol]:
            for site in self.calls_from(member):
                callee = site.callee
                if callee is symbol or (symbol.kind == "class" and callee.parent is symbol):
                    continue
                refs.setdefault(callee.key, {
                    "symbol_name": callee.qualified_name,
                    "file_path": callee.file_path,
                    "line_number": callee.def_line,
                })
        return list(refs.values())[:MAX_CALL_REFS]

    def trace(
        self, root: Definition, max_depth: int = 3, max_steps: int = 28, width: int = 8
    ) -> List[CallSite]:
        """
        Follow calls outwards from a symbol and return them in call order.

        Shallow calls are collected first so one deep branch cannot use up the
        step budget, and each callee is expanded only once. Constructors met on
        the way are not entered: creating an object is a step, its setup is not.
        """
        children: Dict[int, List[Tuple[CallSite, int]]] = defaultdict(list)
        expanded = {root.key}
        queue = deque([(0, root, 0)])
        total = 0
        while queue and total < max_steps:
            node, symbol, depth = queue.popleft()
            if depth >= max_depth:
                continue
            seen: Set[Key] = set()
            for site in self.calls_from(symbol):
                if site.callee.key in seen or site.callee is symbol:
                    continue
                if total >= max_steps or len(seen) >= width:
                    break
                seen.add(site.callee.key)
                total += 1
                children[node].append((site, total))
                if site.callee.kind != "class" and site.callee.key not in expanded:
                    expanded.add(site.callee.key)
                    queue.append((total, site.callee, depth + 1))

        steps: List[CallSite] = []

        def emit(node: int) -> None:
            for site, child in children[node]:
                steps.append(site)
                emit(child)

        emit(0)
        return steps

    # ── Ranking ──────────────────────────────────────────

    @cached_property
    def exported(self) -> Set[Key]:
        """Symbols a package's ``__init__`` makes part of its public surface."""
        found = set()
        for path in self.core_files:
            module = self.modules.get(path)
            if module is None or not path.endswith("__init__.py"):
                continue
            for name in {*module.imports, *(n for n in module.definitions if "." not in n)}:
                value = None if name.startswith("_") else self._lookup(path, name)
                if value is not None and value.kind in ("class", "function"):
                    found.add(value.target.key)
        return found

    def score(self, symbol: Definition) -> float:
        """Estimate how useful a symbol is as a place to start reading."""
        known = self._scores.get(symbol.key)
        if known is not None:
            return known
        score = 1.0 if symbol.docstring else 0.0
        if symbol.key in self.exported:
            score += 4
        elif symbol.parent is not None and symbol.parent.key in self.exported:
            score += 2.5
        score += min((symbol.line_end - symbol.line_start) / 40, 2)
        callers = self._callers.get(symbol.key, [])
        if symbol.kind == "class":
            methods = self.methods(symbol)
            score += min(len(methods) * 0.2, 4) + min(len(callers) * 0.3, 2)
            if ERROR_NAME.search(symbol.name) or not methods:
                score -= 3
        else:
            reach = {site.callee.key for site in self.trace(symbol, 3, 24)}
            score += min(len(reach) * 0.35, 6)
            if any(ENTRY_DECORATOR.search(name) for name in symbol.decorators):
                score += 3
            if symbol.name in ENTRY_NAMES:
                score += 1.5
            if not callers:
                score += 0.5
            if symbol.is_property:
                score *= 0.3
        if symbol.name.startswith("_") and symbol.name != "__call__":
            score *= 0.25
        if symbol.parent is not None and symbol.parent.name.startswith("_"):
            score *= 0.4
        if symbol.is_nested:
            score *= 0.2
        if self.categories[symbol.file_path] != "core":
            score *= 0.1
        self._scores[symbol.key] = score
        return score

    def ranked(self, symbols: Iterable[Definition]) -> List[Definition]:
        return sorted(symbols, key=lambda s: (-self.score(s), s.file_path, s.line_start))

    def symbols_in(self, paths: Iterable[str], nested: bool = False) -> List[Definition]:
        """Return the symbols of some files in source order."""
        return [
            symbol for path in paths for symbol in self.file_symbols.get(path, [])
            if nested or not symbol.is_nested
        ]

    @cached_property
    def core_symbols(self) -> List[Definition]:
        return self.ranked(self.symbols_in(self.core_files))

    def entry_points(self, limit: int = 10, callables_only: bool = False) -> List[Definition]:
        """
        Return the best starting points, avoiding runs of near-identical wrappers.

        ``callables_only`` keeps functions whose calls can be followed further.
        """
        selected: List[Definition] = []
        wrappers: Dict[Any, int] = defaultdict(int)
        for symbol in self.core_symbols:
            if len(selected) == limit:
                break
            if symbol.name.startswith("_") and symbol.name != "__call__":
                continue
            if symbol.kind != "class":
                callees = frozenset(site.callee.key for site in self.calls_from(symbol))
                if callables_only and not callees:
                    continue
                wrappers[symbol.file_path, callees] += 1
                if callees and wrappers[symbol.file_path, callees] > 2:
                    continue
            elif callables_only:
                continue
            selected.append(symbol)
        return selected

    def find_symbol(self, name: str) -> Optional[Definition]:
        """
        Find a symbol by qualified name, bare name, dotted path, or ``path::name``.

        Ambiguous names resolve to the highest ranked match in core code.
        """
        name = name.strip().removesuffix("()")
        path, separator, qualified = name.rpartition("::")
        if separator:
            path = normalize_repo_path(path)
            return next((s for s in self.by_name.get(qualified, []) if s.file_path == path), None)
        if not name:
            return None
        matches = self.by_name.get(name, [])
        if not matches:
            # "send", or "requests.sessions.Session.send" with its module spelled out
            matches = [
                symbol for symbols in self.file_symbols.values() for symbol in symbols
                if symbol.qualified_name.endswith(f".{name}")
                or f"{module_name(symbol.file_path)}.{symbol.qualified_name}" == name
            ]
        return next(iter(self.ranked(matches)), None)

    def unique_name(self, symbol: Definition) -> str:
        """Return a name that ``find_symbol`` maps back to this symbol."""
        if self.find_symbol(symbol.qualified_name) is symbol:
            return symbol.qualified_name
        return f"{symbol.file_path}::{symbol.qualified_name}"

    def summarize(self, symbol: Definition) -> Dict[str, Any]:
        """Describe a symbol in the shape of ``WikiSymbolSummary``."""
        return {
            "name": symbol.name,
            "qualified_name": symbol.qualified_name,
            "kind": symbol.kind,
            "file_path": symbol.file_path,
            "line_start": symbol.line_start,
            "line_end": symbol.line_end,
            "signature": symbol.signature,
            "docstring": symbol.docstring,
            "parent_symbol": symbol.parent.qualified_name if symbol.parent else None,
            "callers": self.caller_refs(symbol),
            "callees": self.callee_refs(symbol),
        }

    # ── Files ────────────────────────────────────────────

    @cached_property
    def edges(self) -> Dict[Tuple[str, str], Dict[str, Any]]:
        return import_edges(self.sources)

    @cached_property
    def core_edges(self) -> List[Dict[str, Any]]:
        return [
            edge for pair, edge in sorted(self.edges.items())
            if all(self.categories[path] == "core" for path in pair)
        ]

    @cached_property
    def degrees(self) -> Dict[str, List[int]]:
        """Map each core file to [core files importing it, core files it imports]."""
        degrees: Dict[str, List[int]] = {path: [0, 0] for path in self.core_files}
        for edge in self.core_edges:
            degrees[edge["target"]][0] += 1
            degrees[edge["source"]][1] += 1
        return degrees

    def file_score(self, path: str) -> float:
        incoming, outgoing = self.degrees.get(path, (0, 0))
        score = (
            len(self.file_symbols.get(path, [])) + 3 * incoming + outgoing
            + self.line_counts[path] / 50
        )
        return score * (0.3 if path.endswith("__init__.py") else 1)

    def by_importance(self, paths: Iterable[str]) -> List[str]:
        return sorted(paths, key=lambda path: (-self.file_score(path), path))

    def file_summary(self, path: str) -> str:
        """Describe a file by its docstring, or else by what it defines."""
        module = self.modules.get(path)
        text = describe_docstring(module.docstring) if module else ""
        if text:
            return _sentence(text)
        top = [s for s in self.file_symbols.get(path, []) if s.parent is None]
        if top:
            return f"Defines {_join_names([s.name for s in self.ranked(top)])}."
        language = ChunkingService.detect_language(path)
        if language in NON_CODE_LANGUAGES:
            prose = next(_paragraphs(self.sources[path]), None)
            if prose:
                return _sentence(_shorten(_inline(prose[0]), 200))
        return f"{count_of(self.line_counts[path], 'line')} of {language} source."

    # ── Pages ────────────────────────────────────────────

    @cached_property
    def pages(self) -> List["Page"]:
        return _build_pages(self)

    @cached_property
    def page_by_slug(self) -> Dict[str, "Page"]:
        return {page.slug: page for page in self.pages}

    @cached_property
    def page_for_file(self) -> Dict[str, "Page"]:
        """Map each file to its most specific page."""
        owners: Dict[str, Page] = {}
        for page in sorted(self.pages, key=lambda item: -len(item.files)):
            for path in page.files:
                if path not in owners or page.kind == "module":
                    owners[path] = page
        return owners


# ── Index cache ──────────────────────────────────────────

_INDEX_CACHE: "OrderedDict[str, CodeIndex]" = OrderedDict()
_INDEX_CACHE_SIZE = 6
_INDEX_LOCK = threading.Lock()  # also stops concurrent requests building the same index


def get_code_index(source_files: Dict[str, str]) -> CodeIndex:
    """Return the index of a snapshot, reusing it while no file has changed."""
    digest = hashlib.sha256()
    for path in sorted(source_files):
        content = source_files[path].encode("utf-8", "surrogatepass")
        digest.update(f"{path}\0{len(content)}\0".encode("utf-8", "surrogatepass"))
        digest.update(content)
    key = digest.hexdigest()
    with _INDEX_LOCK:
        index = _INDEX_CACHE.pop(key, None) or CodeIndex(source_files)
        _INDEX_CACHE[key] = index
        while len(_INDEX_CACHE) > _INDEX_CACHE_SIZE:
            _INDEX_CACHE.popitem(last=False)
    return index


# ── Pages ────────────────────────────────────────────────

def module_name(path: str) -> str:
    """Return the dotted name of a Python module, or a short path for other files."""
    path = path.removeprefix("src/")
    if not path.endswith(".py"):
        return path
    return path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")


@dataclass(eq=False)
class Page:
    slug: str
    title: str
    category: str  # core | tests | docs | config
    kind: str  # package | module | category
    group: str
    files: List[str]
    primary_file: str
    summary: str


def page_summary(index: CodeIndex, page: Page) -> Dict[str, Any]:
    """Describe a page in the shape of ``WikiPageSummary``."""
    return {
        "slug": page.slug,
        "title": page.title,
        "category": page.category,
        "summary": page.summary,
        "file_paths": list(page.files),
        "file_count": len(page.files),
        "symbol_count": sum(len(index.file_symbols.get(path, [])) for path in page.files),
        "line_count": sum(index.line_counts[path] for path in page.files),
        "primary_file": page.primary_file,
    }


CATEGORY_PAGES = {
    "tests": ("Test suite", "Automated tests"),
    "docs": ("Documentation & examples", "Documentation, guides and examples"),
    "config": ("Project configuration", "Licensing, automation, packaging and tooling files"),
}


def _package_summary(index: CodeIndex, paths: List[str], primary: str) -> str:
    """Prefer the package's own docstring over a list of its modules."""
    package = index.modules.get(next((p for p in paths if p.endswith("__init__.py")), ""))
    if package is not None and describe_docstring(package.docstring):
        return index.file_summary(package.path)
    names = [
        PurePosixPath(path).stem for path in index.by_importance(paths)
        if not path.endswith("__init__.py")
    ]
    if len(paths) == 1 or not names:
        return index.file_summary(primary)
    return f"{count_of(len(paths), 'module')} including {_join_names(names)}."


def _build_pages(index: CodeIndex) -> List[Page]:
    """
    Give each core package a page, each of its substantial modules another one,
    and tests, docs and configuration a single page each.
    """
    groups: Dict[str, List[str]] = defaultdict(list)
    for path in index.core_files:
        groups[_group(path)].append(path)
    substantial = [
        path for paths in groups.values() if len(paths) > 1 for path in paths
        if not path.endswith("__init__.py")
        and (index.file_symbols.get(path) or index.line_counts[path] >= 30)
    ]
    own_page = set(index.by_importance(substantial)[:MAX_MODULE_PAGES])

    slugs: Set[str] = set()

    def slug(*candidates: str) -> str:
        number = 2
        options = iter(candidates)
        candidate = next(options)
        while candidate in slugs:
            candidate = next(options, None) or f"{candidates[0]}-{number}"
            number += 1
        slugs.add(candidate)
        return candidate

    pages: List[Page] = []
    order = sorted(
        groups, key=lambda group: (-sum(map(index.file_score, groups[group])), group)
    )
    # Packages claim their slug first: subsystem links point at them.
    package_slugs = {group: slug("root" if group == "(root)" else group) for group in order}
    for group in order:
        paths = groups[group]
        primary = index.by_importance(paths)[0]
        if group == "(root)":
            title = "Root modules" if len(paths) > 1 else module_name(primary)
        else:
            title = group.replace("/", ".") if primary.endswith(".py") else group
        pages.append(Page(
            package_slugs[group], title, "core", "package", group, sorted(paths), primary,
            _package_summary(index, paths, primary),
        ))
        for path in index.by_importance(own_page.intersection(paths)):
            short = path.removeprefix("src/")
            pages.append(Page(
                slug(str(PurePosixPath(short).with_suffix("")), short, path),
                module_name(path), "core", "module", group, [path], path,
                index.file_summary(path),
            ))

    for category, (title, description) in CATEGORY_PAGES.items():
        paths = sorted(p for p, kind in index.categories.items() if kind == category)
        if not paths:
            continue
        readme = _readme(index.sources)
        primary = readme if readme in paths else max(
            paths, key=lambda p: (len(index.file_symbols.get(p, [])), index.line_counts[p], p)
        )
        names = [PurePosixPath(p).name for p in sorted(paths, key=lambda p: (p != primary, p))]
        pages.append(Page(
            slug(category, f"project-{category}"), title, category, "category", category, paths,
            primary, f"{description}: {count_of(len(paths), 'file')} including "
                     f"{_join_names(names, 3)}.",
        ))
    return pages


def _subsystems(index: CodeIndex) -> List[Dict[str, Any]]:
    result = []
    for package in index.pages:
        if package.kind != "package":
            continue
        summary = page_summary(index, package)
        result.append({
            "slug": package.slug,
            "name": package.title,
            "description": package.summary,
            "file_count": summary["file_count"],
            "symbol_count": summary["symbol_count"],
            "line_count": summary["line_count"],
            "primary_file": package.primary_file,
            "pages": [
                page_summary(index, page) for page in index.pages
                if page.category == "core" and page.group == package.group
            ],
        })
    return result


# ── Citations ────────────────────────────────────────────

def make_citation(
    sources: Dict[str, str],
    repo_meta: Dict[str, Any],
    path: str,
    start: int,
    end: int,
    symbol: Optional[str] = None,
    score: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Check a span against the stored source and describe it as a ``CitationRef``.

    ``repo_meta["pinned_files"]``, when present, lists the files whose indexed
    content matches the commit; other files are never cited at that commit.
    ``repo_meta["sources_verified"]`` is False when the source itself had to be
    reconstructed, in which case no span in it counts as verified.
    """
    checked = verify_citation_span(
        sources.get(path), path, start, end, symbol_name=symbol, max_snippet_chars=700
    )
    pinned = repo_meta.get("pinned_files")
    return {
        "file_path": checked.file_path,
        "line_start": start,
        "line_end": end,
        "symbol_name": symbol,
        "commit_sha": repo_meta.get("commit_sha") if pinned is None or path in pinned else None,
        "verified": checked.verified and repo_meta.get("sources_verified", True),
        "snippet": checked.snippet or None,
        "relevance_score": None if score is None else round(score, 3),
    }


class _Citer:
    """Writes inline citations and keeps a verified record of each one."""

    def __init__(self, index: CodeIndex, repo_meta: Dict[str, Any]):
        self.index = index
        self.meta = repo_meta
        self.citations: Dict[Tuple[str, int, int], Dict[str, Any]] = {}

    def span(self, path: str, start: int, end: int, symbol: Optional[str] = None) -> str:
        if (path, start, end) not in self.citations:
            self.citations[path, start, end] = make_citation(
                self.index.sources, self.meta, path, start, end, symbol
            )
        return f"`{path}:L{start}-L{end}`"

    def file(self, path: str) -> str:
        """Cite a whole file, or name it when it is empty."""
        lines = self.index.line_counts[path]
        return self.span(path, 1, lines) if lines else f"`{path}`"

    def symbol(self, symbol: Definition) -> str:
        return self.span(
            symbol.file_path, symbol.line_start, symbol.line_end, symbol.qualified_name
        )

    def call(self, site: CallSite) -> str:
        caller = site.caller.qualified_name if site.caller else None
        return self.span(site.file_path, site.line, site.line, caller)

    def edge(self, edge: Dict[str, Any]) -> str:
        return self.span(edge["source"], edge["line_number"], edge["line_number"])


# ── README ───────────────────────────────────────────────

def _readme(sources: Dict[str, str]) -> Optional[str]:
    names = [path for path in sources if PurePosixPath(path).name.upper().startswith("README")]
    return min(names, key=lambda path: (path.count("/"), path), default=None)


def _readme_intro(sources: Dict[str, str], count: int = 2) -> List[Tuple[str, str, int, int]]:
    """Return the first real paragraphs of the top-level README with their location."""
    path = _readme(sources)
    found: List[Tuple[str, str, int, int]] = []
    if path is None or "/" in path:
        return found
    for text, start, end in _paragraphs(sources[path]):
        plain = _inline(text)
        if len(re.findall(r"[A-Za-z]{2,}", plain)) >= 6:
            found.append((_shorten(plain, 480), path, start, end))
        if len(found) == count:
            break
    return found


# ── Flowcharts ───────────────────────────────────────────

def _flowchart(
    direction: str,
    nodes: Sequence[Tuple[str, str, Optional[str]]],
    edges: Sequence[Tuple[str, str, int]],
    highlight: Sequence[str] = (),
) -> str:
    """Render (key, label, cluster) nodes and (source, target, weight) edges."""
    used: Set[str] = set()
    ids = {key: mermaid_id(label, used) for key, label, _ in nodes}
    lines = [f"flowchart {direction}"]
    clusters: Dict[Optional[str], List[str]] = {}
    for key, label, cluster in nodes:
        clusters.setdefault(cluster, []).append(f'{ids[key]}["{mermaid_label(label)}"]')
    for cluster, members in clusters.items():
        if cluster is None or len(clusters) == 1:
            lines += [f"    {member}" for member in members]
            continue
        lines.append(f'    subgraph {mermaid_id(cluster, used, "g")}["{mermaid_label(cluster)}"]')
        lines += [f"        {member}" for member in members]
        lines.append("    end")
    for source, target, weight in edges:
        arrow = f"-->|{weight}|" if weight > 1 else "-->"
        lines.append(f"    {ids[source]} {arrow} {ids[target]}")
    marked = [ids[key] for key in highlight if key in ids]
    if marked:
        lines.append("    classDef focus stroke-width:3px")
        lines.append(f"    class {','.join(marked)} focus")
    return "\n".join(lines)


def _architecture_mermaid(index: CodeIndex, max_nodes: int = 14, max_edges: int = 26) -> str:
    """Connect the core subsystems, or the main modules when there are few of them."""
    packages = [page for page in index.pages if page.kind == "package"]
    weights: Dict[Tuple[str, str], int] = defaultdict(int)
    if len(packages) >= 4:
        shown = packages[:max_nodes]
        groups = {page.group for page in shown}
        for edge in index.core_edges:
            source, target = _group(edge["source"]), _group(edge["target"])
            if source != target and groups.issuperset((source, target)):
                weights[source, target] += 1
        nodes = [(page.group, page.title, None) for page in shown]
        ranked = sorted(weights.items(), key=lambda item: (-item[1], item[0]))
    else:
        paths = index.by_importance(index.core_files)[:max_nodes]
        for edge in index.core_edges:
            if {edge["source"], edge["target"]} <= set(paths):
                weights[edge["source"], edge["target"]] = 1
        titles = {page.group: page.title for page in packages}
        nodes = [(path, module_name(path), titles[_group(path)]) for path in paths]
        # Edges between the modules that matter most survive the cap.
        ranked = sorted(weights.items(), key=lambda item: (
            -index.file_score(item[0][0]) - index.file_score(item[0][1]), item[0]
        ))
    if not nodes:
        return 'flowchart TD\n    n_empty["No core modules indexed"]'
    # First one edge for every node that has any, then the strongest of the rest.
    linked: Set[str] = set()
    chosen = []
    for pair, weight in ranked:
        if not linked.issuperset(pair):
            linked.update(pair)
            chosen.append((*pair, weight))
    chosen += [edge for edge in ((*pair, w) for pair, w in ranked) if edge not in chosen]
    return _flowchart("TD", nodes, chosen[:max_edges])


def _page_mermaid(index: CodeIndex, page: Page, max_nodes: int = 16) -> Optional[str]:
    """Show how a page's modules connect to each other and their neighbours."""
    members = set(page.files)
    edges = [e for e in index.core_edges if e["source"] in members or e["target"] in members]
    if page.category != "core" or not edges:
        return None
    connected = {path for edge in edges for path in (edge["source"], edge["target"])}
    # The page's own modules come first; neighbours fill the space left.
    ranked = sorted(connected, key=lambda p: (p not in members, -index.file_score(p), p))
    shown = set(ranked[:max_nodes])
    visible = [(e["source"], e["target"], 1) for e in edges if {e["source"], e["target"]} <= shown]
    return _flowchart(
        "LR", [(path, module_name(path), None) for path in ranked[:max_nodes]],
        visible[:30], highlight=page.files if page.kind == "module" else (),
    )


# ── Overview ─────────────────────────────────────────────

def _meta_id(meta: Dict[str, Any]) -> int:
    return meta.get("id") or meta.get("repository_id") or 0


def _meta_name(meta: Dict[str, Any]) -> str:
    return meta.get("name") or meta.get("repository_name") or "repository"


def _headline(index: CodeIndex, meta: Dict[str, Any]) -> str:
    """Summarise the repository in one sentence, preferring its own words."""
    if meta.get("description"):
        return _shorten(_inline(meta["description"]), 200)
    intro = _readme_intro(index.sources, 1)
    if intro:
        return _shorten(_SENTENCE_END.split(intro[0][0])[0], 200)
    for page in index.pages:
        module = index.modules.get(next((p for p in page.files if p.endswith("__init__.py")), ""))
        text = describe_docstring(module.docstring, 200) if module else ""
        if text:
            return text
    return (
        f"{_meta_name(meta)}: {count_of(len(index.core_files), 'core file')} and "
        f"{count_of(len(index.core_symbols), 'symbol')}"
    )


def _symbol_line(cite: _Citer, symbol: Definition) -> str:
    text = describe_docstring(symbol.docstring, 180)
    description = f"{_sentence(text)} " if text else ""
    return f"`{symbol.qualified_name}` ({symbol.kind}) – {description}{cite.symbol(symbol)}"


def flow_steps(cite: _Citer, steps: Sequence[CallSite]) -> List[str]:
    """Number calls in order, each with its call line and the code it reaches."""
    lines = []
    for number, site in enumerate(steps, 1):
        caller = site.caller.qualified_name if site.caller else "module"
        verb = "creates" if site.callee.kind == "class" else "calls"
        lines.append(
            f"{number}. `{caller}` {verb} `{site.callee.qualified_name}` at {cite.call(site)}, "
            f"defined in {cite.symbol(site.callee)}"
        )
    return lines


def _overview_markdown(index: CodeIndex, meta: Dict[str, Any], scope: Dict[str, Any]) -> str:
    cite = _Citer(index, meta)
    name = _meta_name(meta)
    subsystems = [page for page in index.pages if page.kind == "package"]
    parts: List[str] = [f"## What {name} is"]
    intro = _readme_intro(index.sources)
    for text, path, start, end in intro:
        parts.append(f"{_sentence(text)} {cite.span(path, start, end)}")
    if not intro:
        parts.append(_sentence(_headline(index, meta)))

    classes = sum(symbol.kind == "class" for symbol in index.core_symbols)
    core_lines = sum(index.line_counts[path] for path in index.core_files)
    parts.append("## Architecture at a glance")
    parts.append(
        f"The core is {count_of(len(index.core_files), 'file')} with "
        f"{count_of(core_lines, 'line')} in {count_of(len(subsystems), 'subsystem')}. It defines "
        f"{count_of(classes, 'class')} and "
        f"{count_of(len(index.core_symbols) - classes, 'function')} (methods included), connected "
        f"by {count_of(len(index.core_edges), 'internal import')}."
    )
    hubs = [
        path for path in sorted(index.core_files, key=lambda p: (-index.degrees[p][0], p))[:5]
        if index.degrees[path][0] > 1
    ]
    if hubs:
        parts.append("The modules most of the code depends on:")
        parts.append("\n".join(
            f"- `{module_name(path)}` is imported by "
            f"{count_of(index.degrees[path][0], 'core file')}. "
            f"{index.file_summary(path)} {cite.file(path)}"
            for path in hubs
        ))

    if subsystems:
        parts.append("## Subsystems")
        for page in subsystems[:12]:
            summary = page_summary(index, page)
            top = [
                symbol for symbol in index.ranked(index.symbols_in(page.files))
                if symbol.parent is None and not symbol.name.startswith("_")
            ][:3]
            parts.append(f"### {page.title}")
            parts.append(
                f"{page.summary} It holds {count_of(summary['file_count'], 'file')} and "
                f"{count_of(summary['symbol_count'], 'symbol')}; start in "
                f"{cite.file(page.primary_file)}."
            )
            if top:
                parts.append("\n".join(f"- {_symbol_line(cite, symbol)}" for symbol in top))
        if len(subsystems) > 12:
            parts.append(f"{count_of(len(subsystems) - 12, 'smaller subsystem')} not described here.")

    entries = index.entry_points(8)
    if entries:
        parts.append("## Key entry points")
        parts.append("\n".join(f"- {_symbol_line(cite, symbol)}" for symbol in entries))

    root = next(iter(index.entry_points(1, callables_only=True)), None)
    if root is not None:
        parts.append(f"## Control flow from `{root.qualified_name}`")
        parts.append(f"The calls that can be resolved statically from {cite.symbol(root)}:")
        parts.append("\n".join(flow_steps(cite, index.trace(root, 3, 12, width=5))))

    others = [page for page in index.pages if page.kind == "category"]
    if others:
        parts.append("## Tests, documentation and tooling")
        parts.append("\n".join(f"- **{page.title}** – {page.summary}" for page in others))
    skipped = scope.get("skipped_files") or 0
    if skipped:
        parts.append(
            f"Not indexed, and so not described here: {count_of(skipped, 'file')} outside the "
            "supported source formats or size limits."
        )
    return "\n\n".join(parts)


def build_wiki_overview(
    repo_meta: Dict[str, Any], source_files: Dict[str, str], chunks: Any = None
) -> Dict[str, Any]:
    """Build the wiki landing page in the shape of ``WikiOverviewResponse``."""
    index = get_code_index(source_files)
    scope = repo_meta.get("indexed_scope") or {}
    if not {"indexed_files", "skipped_files", "total_lines", "languages"} <= scope.keys():
        scope = build_indexed_scope(index.sources, scope.get("skipped_files", 0))
    return {
        "repository_id": _meta_id(repo_meta),
        "repository_name": _meta_name(repo_meta),
        "commit_sha": repo_meta.get("commit_sha"),
        "branch": repo_meta.get("branch") or "main",
        "headline": _headline(index, repo_meta),
        "overview_markdown": _overview_markdown(index, repo_meta, scope),
        "indexed_scope": scope,
        "architecture_mermaid": _architecture_mermaid(index),
        "entry_points": [index.summarize(symbol) for symbol in index.entry_points(10)],
        "subsystems": _subsystems(index),
        "pages": [page_summary(index, page) for page in index.pages],
    }


# ── Page detail ──────────────────────────────────────────

def _module_walkthrough(index: CodeIndex, path: str, cite: _Citer) -> List[str]:
    """Describe one module's main classes and functions in source order."""
    parts = []
    top = index.ranked(s for s in index.file_symbols.get(path, []) if s.parent is None)
    classes = [symbol for symbol in top if symbol.kind == "class"][:6]
    functions = [symbol for symbol in top if symbol.kind == "function"][:8]
    for cls in sorted(classes, key=lambda s: s.line_start):
        text = describe_docstring(cls.docstring)
        bases = [base.qualified_name for base in index.bases(cls)]
        parts.append(f"### `{cls.qualified_name}`")
        parts.append(" ".join(filter(None, [
            _sentence(text), f"Extends {_join_names(bases)}." if bases else "", cite.symbol(cls),
        ])))
        methods = [s for s in index.ranked(index.methods(cls)) if not s.name.startswith("_")][:6]
        if methods:
            parts.append("\n".join(
                f"- {_symbol_line(cite, symbol)}"
                for symbol in sorted(methods, key=lambda s: s.line_start)
            ))
    if functions:
        parts.append("### Functions")
        parts.append("\n".join(
            f"- {_symbol_line(cite, symbol)}"
            for symbol in sorted(functions, key=lambda s: s.line_start)
        ))
    hidden = len(top) - len(classes) - len(functions)
    if hidden:
        parts.append(f"The file also defines {count_of(hidden, 'smaller top-level symbol')}.")
    return parts


def _package_walkthrough(index: CodeIndex, page: Page, cite: _Citer) -> List[str]:
    """Describe what each file of a page defines, most important first."""
    parts = []
    paths = index.by_importance(page.files)
    for path in paths[:10]:
        parts.append(f"### `{module_name(path)}`")
        parts.append(f"{index.file_summary(path)} {cite.file(path)}")
        public = [
            symbol for symbol in index.ranked(index.file_symbols.get(path, []))
            if symbol.parent is None and not symbol.name.startswith("_")
        ][:5]
        if public:
            parts.append("\n".join(f"- {_symbol_line(cite, symbol)}" for symbol in public))
    if len(paths) > 10:
        parts.append(f"{count_of(len(paths) - 10, 'smaller file')} not described here.")
    return parts


def _page_flow(index: CodeIndex, page: Page, cite: _Citer) -> List[str]:
    symbols = index.ranked(index.symbols_in(page.files))
    root = next((s for s in symbols if s.kind != "class" and index.calls_from(s)), None)
    if root is None:
        parts = ["No calls from this code to other repository symbols could be resolved statically."]
    else:
        parts = [
            f"The most connected path starts at `{root.qualified_name}`, {cite.symbol(root)}:",
            "\n".join(flow_steps(cite, index.trace(root, 2, 10))),
        ]
    outside = []
    for symbol in symbols:
        if symbol.name == "__init__":
            continue  # already listed as a use of the class
        site = next((c for c in index.calls_to(symbol) if c.file_path not in page.files), None)
        if site is not None:
            caller = site.caller.qualified_name if site.caller else module_name(site.file_path)
            outside.append(f"- `{caller}` uses `{symbol.qualified_name}` at {cite.call(site)}")
        if len(outside) == 6:
            break
    if outside:
        parts += ["Other parts of the code reach it from here:", "\n".join(outside)]
    return parts


def _page_narrative(
    index: CodeIndex, page: Page, cite: _Citer,
    imports_from: List[Dict[str, Any]], imported_by: List[Dict[str, Any]],
) -> str:
    parts = ["## Purpose", f"{page.summary} {cite.file(page.primary_file)}"]
    if page.kind == "module" and page.primary_file in index.modules:
        # The summary is the first paragraph; later ones often explain the design.
        docstring = index.modules[page.primary_file].docstring or ""
        prose = [text for text, _, _ in _paragraphs(docstring) if " " in text.strip()]
        parts += [_shorten(_inline(text), 400) for text in prose[1:3]]

    parts.append("## Module walkthrough" if page.category == "core" else "## Contents")
    if page.kind == "module":
        parts += _module_walkthrough(index, page.primary_file, cite)
    else:
        parts += _package_walkthrough(index, page, cite)
    if page.category != "core":
        return "\n\n".join(parts)

    parts += ["## Data and control flow", *_page_flow(index, page, cite), "## Dependencies"]
    if not imports_from and not imported_by:
        parts.append("No imports connect this code to other core files.")
    for title, edges, other in (
        ("Depends on", imports_from, "target"), ("Used by", imported_by, "source"),
    ):
        first = {edge[other]: edge for edge in reversed(edges)}
        if first:
            listed = index.by_importance(first)
            lines = [
                f"- `{module_name(path)}` through {cite.edge(first[path])}" for path in listed[:8]
            ]
            if len(listed) > 8:
                lines.append(f"- and {len(listed) - 8} more")
            parts += [f"**{title}**", "\n".join(lines)]

    tests = {
        edge["source"]: edge for (source, target), edge in sorted(index.edges.items(), reverse=True)
        if target in page.files and index.categories[source] == "tests"
    }
    if tests:
        lines = [f"- `{path}` imports it at {cite.edge(tests[path])}" for path in sorted(tests)[:6]]
        if len(tests) > 6:
            lines.append(f"- and {len(tests) - 6} more")
        parts += ["## Tests", "\n".join(lines)]
    return "\n\n".join(parts)


def build_wiki_page(
    slug: str, repo_meta: Dict[str, Any], source_files: Dict[str, str], chunks: Any = None
) -> Optional[Dict[str, Any]]:
    """Build one page in the shape of ``WikiPageDetail``, or None if it is unknown."""
    index = get_code_index(source_files)
    page = index.page_by_slug.get(slug.strip("/"))
    if page is None:
        return None
    members = set(page.files)
    pool = index.core_edges if page.category == "core" else [
        edge for _, edge in sorted(index.edges.items())
    ]
    imports_from = [e for e in pool if e["source"] in members and e["target"] not in members]
    imported_by = [e for e in pool if e["target"] in members and e["source"] not in members]
    symbols = index.ranked(index.symbols_in(page.files))
    cite = _Citer(index, repo_meta)
    narrative = _page_narrative(index, page, cite, imports_from, imported_by)
    return {
        "repository_id": _meta_id(repo_meta),
        "repository_name": _meta_name(repo_meta),
        "commit_sha": repo_meta.get("commit_sha"),
        "slug": page.slug,
        "title": page.title,
        "category": page.category,
        "summary": page.summary,
        "file_paths": list(page.files),
        "narrative_markdown": narrative,
        "mermaid_diagram": _page_mermaid(index, page),
        "key_symbols": [index.summarize(symbol) for symbol in symbols[:MAX_KEY_SYMBOLS]],
        "imports_from": imports_from,
        "imported_by": imported_by,
        "citations": list(cite.citations.values()),
    }


# ── Global search ────────────────────────────────────────

_CHUNK_FIELDS = tuple(CodeChunkData.__dataclass_fields__)
MIN_SEARCH_SCORE = 0.15


def as_chunks(chunks: Any, source_files: Dict[str, str]) -> List[CodeChunkData]:
    """Accept chunk objects, stored rows, or nothing at all."""
    if not chunks:
        return chunk_sources(source_files)
    return [
        chunk if isinstance(chunk, CodeChunkData)
        else CodeChunkData(**{name: chunk.get(name) for name in _CHUNK_FIELDS})
        for chunk in chunks
    ]


def _match_score(query: str, terms: Set[str], name: str, text: str = "") -> float:
    """Score a name in [0, 1]: exact, prefix, substring, then shared words."""
    lowered = name.lower()
    tail = re.split(r"[./]", lowered)[-1]
    if query in (lowered, tail):
        return 1.0
    if lowered.startswith(query) or tail.startswith(query):
        return 0.8 + 0.1 * len(query) / len(lowered)
    if len(query) > 1 and query in lowered:
        return 0.65 + 0.1 * len(query) / len(lowered)
    if not terms:
        return 0.0
    in_name = len(terms & set(tokenize_code(name))) / len(terms)
    in_text = len(terms & set(tokenize_code(text))) / len(terms) if text else 0.0
    return 0.6 * in_name + 0.3 * in_text * (1 - in_name)


def global_search(
    query: str,
    repo_meta: Dict[str, Any],
    source_files: Dict[str, str],
    chunks: Any = None,
    limit: int = 20,
    retriever: Optional[EvidenceRetriever] = None,
) -> Dict[str, Any]:
    """
    Search pages, symbols, files and code, in the shape of ``GlobalSearchResponse``.

    Hits are ordered by score, and every kind that matched keeps some of the
    ``limit`` places. ``total`` counts the matches found before that limit.
    """
    index = get_code_index(source_files)
    text = " ".join(query.split())
    lowered = text.lower().removesuffix("()")
    terms = {t for t in tokenize_code(text) if t not in STOP_WORDS and len(t) > 1}
    found: Dict[str, List[Dict[str, Any]]] = {"page": [], "symbol": [], "file": [], "code": []}

    def add(
        kind: str, score: float, title: str, subtitle: str, path: str,
        start: Optional[int] = None, end: Optional[int] = None,
        slug: Optional[str] = None, snippet: Optional[str] = None,
    ) -> None:
        if score >= MIN_SEARCH_SCORE:
            owner = index.page_for_file.get(path)
            found[kind].append({
                "kind": kind,
                "title": title,
                "subtitle": subtitle,
                "file_path": path,
                "line_start": start,
                "line_end": end,
                "page_slug": slug or (owner.slug if owner else None),
                "score": round(score, 3),
                "snippet": snippet,
            })

    if lowered:
        for page in index.pages:
            score = max(_match_score(lowered, terms, page.title, page.summary),
                        _match_score(lowered, terms, page.slug))
            add("page", score if page.category == "core" else score * 0.8,
                page.title, page.summary, page.primary_file, slug=page.slug)
        for path, symbols in index.file_symbols.items():
            weight = 1.0 if index.categories[path] == "core" else 0.5
            for symbol in symbols:
                score = _match_score(lowered, terms, symbol.qualified_name)
                if score >= MIN_SEARCH_SCORE:
                    # Equal matches are ordered by how central the symbol is.
                    rank = min(max(index.score(symbol), 0), 12) / 12
                    add("symbol", weight * (score * 0.95 + rank * 0.05),
                        symbol.qualified_name, f"{symbol.kind} in {path}", path,
                        symbol.line_start, symbol.line_end, snippet=symbol.signature)
        for path in index.sources:
            score = max(_match_score(lowered, terms, path),
                        _match_score(lowered, terms, PurePosixPath(path).stem) * 0.95)
            add("file", score * (0.95 if index.categories[path] == "core" else 0.6),
                PurePosixPath(path).name, path, path, 1, max(1, index.line_counts[path]))
        if retriever is None:
            retriever = EvidenceRetriever(as_chunks(chunks, index.sources), index.sources)
        for hit in retriever.search(text, top_k=min(limit, 12)):
            if hit.verified:
                add("code", hit.score * 0.9, hit.symbol_name or PurePosixPath(hit.file_path).name,
                    f"{hit.file_path}:L{hit.line_start}-L{hit.line_end}", hit.file_path,
                    hit.line_start, hit.line_end, snippet=hit.snippet[:300] or None)

    def order(hit: Dict[str, Any]) -> Tuple:
        return -hit["score"], hit["title"], hit["file_path"], hit["line_start"] or 0

    reserved = max(1, limit // 5)
    chosen: List[Dict[str, Any]] = []
    rest: List[Dict[str, Any]] = []
    for hits in found.values():
        hits.sort(key=order)
        chosen += hits[:reserved]
        rest += hits[reserved:]
    chosen = sorted(chosen, key=order)[:limit]
    chosen += sorted(rest, key=order)[: limit - len(chosen)]
    return {
        "repository_id": _meta_id(repo_meta),
        "query": query,
        "total": sum(map(len, found.values())),
        "hits": sorted(chosen, key=order),
    }
