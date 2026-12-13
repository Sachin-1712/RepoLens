"""
Commit history and semantic diffs of local Git repositories.

A semantic diff compares two snapshots by their AST symbols and import edges, so
moved lines, comments and reformatting are not reported as changes. Repositories
are only ever read.
"""

import ast
import logging
import os
import re
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Set, Tuple, Union

import git

from app.config import settings
from app.services.chunking import ChunkingService, parse_python
from app.services.ingestion import IngestionService
from app.services.wiki import (
    CodeIndex,
    Definition,
    collect_definitions,
    count_of,
    get_code_index,
    import_edges,
    is_code,
    page_summary,
)

logger = logging.getLogger(__name__)

# The tree of a commit without files. Git knows it even when nothing stores it.
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
WORKING = "WORKING"
GIT_ERRORS = (git.GitError, OSError, ValueError)
MAX_PR_ITEMS = 25


class GitUnavailableError(RuntimeError):
    """The path holds no readable Git repository."""


class UnknownRefError(ValueError):
    """A requested revision does not exist in the repository."""


# ── History ──────────────────────────────────────────────

def _is_dirty(repository: git.Repo) -> bool:
    return bool(repository.git.status("--porcelain", "-z"))


def list_recent_commits(repo_path: Union[str, Path], limit: int = 15) -> Dict[str, Any]:
    """
    List commits reachable from HEAD, newest first.

    Works on detached heads and shallow clones, whose oldest commit is compared
    with an empty tree. Returns no commits when there is no history to read.
    """
    result: Dict[str, Any] = {
        "repository_id": 0, "has_uncommitted_changes": False, "commits": [],
    }
    try:
        with git.Repo(repo_path) as repository:
            result["has_uncommitted_changes"] = _is_dirty(repository)
            if not repository.head.is_valid():
                return result  # no commit yet
            log = repository.git.log(
                "HEAD", f"--max-count={max(1, limit)}", "--shortstat", "--no-ext-diff",
                "--diff-merges=first-parent", "--format=%x1e%H%x1f%h%x1f%s%x1f%an%x1f%aI%x1f",
            )
    except GIT_ERRORS as exc:
        logger.info("No commit history at %s: %s", repo_path, exc)
        return result
    for record in log.split("\x1e")[1:]:
        sha, short_sha, message, author, date, stat = record.split("\x1f", 5)
        changed = re.search(r"(\d+) files? changed", stat)
        result["commits"].append({
            "sha": sha,
            "short_sha": short_sha,
            "message": message,
            "author": author,
            "date": date,
            "files_changed": int(changed[1]) if changed else 0,
        })
    return result


# ── Snapshots ────────────────────────────────────────────

class _Revision(NamedTuple):
    label: str  # what the caller asked for, e.g. "HEAD~1"
    tree: Optional[str]  # an object name, or None for the working tree


def _resolve(repository: git.Repo, ref: str) -> Optional[str]:
    """Return the commit a ref names, or None. Never lets a ref act as an option."""
    try:
        return repository.git.rev_parse(
            "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}"
        )
    except GIT_ERRORS:
        return None


def _revision(repository: git.Repo, ref: str) -> _Revision:
    ref = ref.strip()
    if ref.upper() == WORKING:
        return _Revision(WORKING, None)
    if ref == EMPTY_TREE:
        return _Revision(EMPTY_TREE, EMPTY_TREE)
    sha = _resolve(repository, ref)
    if sha:
        return _Revision(ref, sha)
    # The parent of a root commit, or of a shallow clone's oldest one, is "nothing".
    parent = re.fullmatch(r"(.+?)(?:~1?|\^1?)", ref)
    if parent and _resolve(repository, parent[1]):
        return _Revision(EMPTY_TREE, EMPTY_TREE)
    raise UnknownRefError(f"Unknown revision: {ref[:100]}")


def _choose_revisions(
    repository: git.Repo, base_ref: Optional[str], head_ref: Optional[str]
) -> Tuple[_Revision, _Revision]:
    """Fill in whichever side of the comparison the caller left out."""
    has_commit = repository.head.is_valid()
    start = "HEAD" if has_commit else EMPTY_TREE
    if head_ref and head_ref.strip():
        head = _revision(repository, head_ref)
    elif base_ref and base_ref.strip():
        base = _revision(repository, base_ref)
        current = _revision(repository, start)
        # Comparing HEAD with itself says nothing; the edits on top of it do.
        head = _revision(repository, WORKING) if base.tree == current.tree else current
    else:
        head = _revision(repository, WORKING if _is_dirty(repository) or not has_commit else start)
    if base_ref and base_ref.strip():
        base = _revision(repository, base_ref)
    elif head.tree is None:
        base = _revision(repository, start)
    elif head.tree == EMPTY_TREE:
        base = head
    else:
        base = _revision(repository, f"{head.label}~1")
    if base.tree is None:
        raise UnknownRefError("The working tree can only be the head of a comparison")
    return base, head


def _changed_paths(repository: git.Repo, base: _Revision, head: _Revision) -> List[str]:
    """List changed files. A rename counts as a removal and an addition."""
    trees = [base.tree] + ([head.tree] if head.tree else [])
    output = repository.git.diff(
        "--name-only", "--no-renames", "--no-ext-diff", "--no-textconv", "-z", *trees, "--"
    )
    paths = set(output.split("\0"))
    if head.tree is None:
        paths |= set(
            repository.git.ls_files("--others", "--exclude-standard", "-z").split("\0")
        )
    return sorted(path for path in paths if path)


def _is_indexed(path: str) -> bool:
    """Apply the same file rules as indexing, so both describe the same code."""
    parsed = PurePosixPath(path)
    return not IngestionService.IGNORED_DIRS.intersection(parsed.parts[:-1]) and (
        parsed.suffix in IngestionService.SUPPORTED_EXTENSIONS
        or parsed.name.upper().startswith("README")
    )


def _working_files(root: Path, paths: List[str]) -> Iterator[Tuple[str, str]]:
    for path in paths:
        file = root / path
        try:
            if file.is_symlink() or not file.is_file():
                continue
            if file.stat().st_size > settings.MAX_FILE_BYTES:
                continue
        except OSError:
            continue
        content = IngestionService.read_file_safe(file)
        if content is not None:
            yield path, content


def _tree_files(
    repository: git.Repo, tree: str, only: Optional[Set[str]] = None
) -> Iterator[Tuple[str, str]]:
    """Yield the indexable files of a commit as text."""
    if tree == EMPTY_TREE:
        return
    for entry in repository.git.ls_tree("-r", "-l", "-z", tree).split("\0"):
        if not entry:
            continue
        details, path = entry.split("\t", 1)
        mode, kind, sha, size = details.split()
        if kind != "blob" or mode == "120000" or int(size) > settings.MAX_FILE_BYTES:
            continue
        if _is_indexed(path) and (only is None or path in only):
            data = repository.odb.stream(bytes.fromhex(sha)).read()
            text = data.decode("utf-8", errors="ignore").replace("\x00", "")
            # Match how a checkout is read, where universal newlines apply.
            yield path, text.replace("\r\n", "\n").replace("\r", "\n")


def _snapshots(
    repository: git.Repo, base: _Revision, head: _Revision, changed: List[str]
) -> Tuple[Dict[str, str], Dict[str, str]]:
    """Return the indexable files on each side; unchanged files are read once."""
    if head.tree is None:
        tracked = repository.git.ls_files("-z").split("\0")
        paths = sorted(path for path in {*tracked, *changed} if path and _is_indexed(path))
        after = dict(_working_files(Path(repository.working_tree_dir), paths))
    else:
        after = dict(_tree_files(repository, head.tree))
    touched = set(changed)
    before = {path: text for path, text in after.items() if path not in touched}
    before.update(_tree_files(repository, base.tree, touched))
    return before, after


# ── Symbols ──────────────────────────────────────────────

def _without_docstring(node: ast.AST) -> List[ast.stmt]:
    body = list(node.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        if isinstance(body[0].value.value, str):
            return body[1:]
    return body


def _fingerprint(symbol: Definition) -> str:
    """Summarise what a definition does, ignoring position, comments and docstrings."""
    body = _without_docstring(symbol.node)
    if symbol.kind == "class":
        # Methods and nested classes are compared on their own.
        members = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        body = [node for node in body if not isinstance(node, members)]
    return "\n".join([symbol.signature, *symbol.decorators, *map(ast.dump, body)])


def _symbols(content: Optional[str], path: str) -> Optional[Dict[str, Definition]]:
    """Return the symbols of a file, {} if it is absent, None if it cannot be parsed."""
    if content is None:
        return {}
    tree = parse_python(content)
    if tree is None:
        return None
    return {s.qualified_name: s for s in collect_definitions(path, tree) if not s.is_nested}


def _change(kind: str, old: Optional[Definition], new: Optional[Definition]) -> Dict[str, Any]:
    """Describe a symbol change; lines are those of the new version when there is one."""
    symbol = new or old
    return {
        "symbol_name": symbol.qualified_name,
        "kind": symbol.kind,
        "file_path": symbol.file_path,
        "change_type": kind,
        "old_signature": old.signature if old else None,
        "new_signature": new.signature if new else None,
        "line_start": symbol.line_start,
        "line_end": symbol.line_end,
    }


def _diff_symbols(
    before: Dict[str, str], after: Dict[str, str], changed: List[str]
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], List[str]]:
    added, removed, modified, unparsed = [], [], [], []
    for path in changed:
        if ChunkingService.detect_language(path) != "python":
            continue
        old, new = _symbols(before.get(path), path), _symbols(after.get(path), path)
        if old is None or new is None:
            # A syntax error is not the removal of everything in the file.
            unparsed.append(path)
            continue
        added += [_change("added", None, new[name]) for name in new if name not in old]
        removed += [_change("removed", old[name], None) for name in old if name not in new]
        modified += [
            _change("modified", old[name], new[name]) for name in new
            if name in old and _fingerprint(old[name]) != _fingerprint(new[name])
        ]
    return added, removed, modified, unparsed


def _diff_edges(
    before: Dict[str, str], after: Dict[str, str], changed: List[str], unparsed: List[str]
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Compare import edges, including those of untouched importers of moved files."""
    code = {path for path in changed if is_code(path)}
    same_files = all((path in before) == (path in after) for path in code)
    candidates = (code if same_files else {*before, *after}) - set(unparsed)
    old, new = import_edges(before, candidates), import_edges(after, candidates)
    return (
        [{**new[key], "change_type": "added"} for key in sorted(new.keys() - old.keys())],
        [{**old[key], "change_type": "removed"} for key in sorted(old.keys() - new.keys())],
    )


def _affected_pages(
    before: Dict[str, str], after: Dict[str, str], changed: List[str]
) -> List[Dict[str, Any]]:
    """Map changed files to wiki pages; deleted files use the page they had before."""
    pages: Dict[str, Dict[str, Any]] = {}
    for sources, paths in (
        (after, [path for path in changed if path in after]),
        (before, [path for path in changed if path in before and path not in after]),
    ):
        if paths:
            index = get_code_index(sources)
            for path in paths:
                page = index.page_for_file[path]
                pages.setdefault(page.slug, page_summary(index, page))
    return list(pages.values())


# ── Pull request text ────────────────────────────────────

def _capped(lines: List[str], limit: int = MAX_PR_ITEMS) -> List[str]:
    return lines[:limit] + ([f"- …and {len(lines) - limit} more"] if len(lines) > limit else [])


def _symbol_bullet(change: Dict[str, Any]) -> str:
    place = f"`{change['file_path']}:L{change['line_start']}-L{change['line_end']}`"
    return f"- `{change['symbol_name']}` ({change['kind']}) in {place}"


def _impact(index: CodeIndex, changes: List[Dict[str, Any]]) -> List[str]:
    """List the callers of modified symbols that were not changed themselves."""
    touched = {(change["file_path"], change["symbol_name"]) for change in changes}
    lines = []
    for change in changes:
        symbol = index.find_symbol(f"{change['file_path']}::{change['symbol_name']}")
        if symbol is None or index.categories[symbol.file_path] != "core":
            continue
        callers = [
            ref for ref in index.caller_refs(symbol)
            if (ref["file_path"], ref["symbol_name"]) not in touched
        ]
        if callers:
            names = ", ".join(
                f"`{ref['symbol_name']}` (`{ref['file_path']}:L{ref['line_number']}`)"
                for ref in callers[:4]
            )
            more = f" and {len(callers) - 4} more" if len(callers) > 4 else ""
            lines.append(f"- `{change['symbol_name']}` is called by {names}{more}")
    return lines


def _pr_markdown(
    result: Dict[str, Any], after: Dict[str, str], unparsed: List[str]
) -> str:
    added, removed, modified = (
        result[f"{kind}_symbols"] for kind in ("added", "removed", "modified")
    )
    resigned = [c for c in modified if c["old_signature"] != c["new_signature"]]
    edges = result["added_edges"] + result["removed_edges"]
    names = {EMPTY_TREE: "an empty tree", WORKING: "the working tree"}
    base, head = (
        names.get(result[key], f"`{result[key]}`") for key in ("base_ref", "head_ref")
    )
    if not result["files_changed"]:
        return f"## Summary\n\nNo differences between {base} and {head}."

    index = get_code_index(after)
    tests = [path for path in result["changed_files"] if index.categories.get(path) == "tests"]
    parts = [
        "## Summary",
        f"Compares {base} with {head}: {count_of(result['files_changed'], 'file')} changed, "
        f"{count_of(len(added), 'symbol')} added, {len(modified)} modified and "
        f"{len(removed)} removed.",
    ]
    for title, changes in (("Added", added), ("Modified", modified), ("Removed", removed)):
        if changes:
            parts += [f"### {title}", "\n".join(_capped(list(map(_symbol_bullet, changes))))]
    if resigned:
        lines = []
        for change in resigned[:10]:
            lines += [f"# {change['file_path']}",
                      f"- {change['old_signature']}", f"+ {change['new_signature']}"]
        if len(resigned) > 10:
            lines.append(f"# and {len(resigned) - 10} more")
        parts += ["### Signature changes", "```diff\n" + "\n".join(lines) + "\n```"]
    impact = _impact(index, modified)
    if impact:
        parts += [
            "### Callers to review",
            "These call modified code but were not changed themselves.",
            "\n".join(_capped(impact, 10)),
        ]
    if edges:
        parts += ["### Dependency changes", "\n".join(_capped([
            f"- {edge['change_type'].capitalize()}: `{edge['source']}` → `{edge['target']}` "
            f"(`{edge['statement']}`)" for edge in edges
        ]))]
    if result["affected_pages"]:
        parts += ["### Affected wiki pages", "\n".join(_capped([
            f"- {page['title']} (`{page['primary_file']}`)" for page in result["affected_pages"]
        ]))]
    parts.append("### Tests")
    parts.append("\n".join(_capped([f"- `{path}`" for path in tests], 10)) if tests
                 else "No test files changed.")
    if unparsed:
        parts += ["### Not analysed", "These files could not be parsed, so their symbols are "
                  "not compared: " + ", ".join(f"`{path}`" for path in unparsed) + "."]
    return "\n\n".join(parts)


# ── Entry point ──────────────────────────────────────────

def build_semantic_diff(
    repo_path: Union[str, Path],
    base_ref: Optional[str] = None,
    head_ref: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Compare two revisions in the shape of ``SemanticDiffResponse``.

    Without refs, uncommitted changes are compared with HEAD; in a clean
    repository HEAD is compared with its parent, or with an empty tree when the
    clone holds no parent. ``WORKING`` names the working tree.

    Raises GitUnavailableError without a Git repository and UnknownRefError for
    a revision that does not exist.
    """
    if not os.path.isdir(repo_path):
        raise GitUnavailableError("The repository directory no longer exists")
    try:
        repository = git.Repo(repo_path)
        if repository.bare:
            raise GitUnavailableError("The repository has no working tree")
    except GIT_ERRORS as exc:
        raise GitUnavailableError("The indexed directory is not a Git repository") from exc
    with repository:
        try:
            base, head = _choose_revisions(repository, base_ref, head_ref)
            changed = _changed_paths(repository, base, head)
            before, after = _snapshots(repository, base, head, changed)
        except UnknownRefError:
            raise
        except GIT_ERRORS as exc:
            logger.warning("Cannot compare revisions of %s: %s", repo_path, exc)
            raise GitUnavailableError("Git could not read the requested revisions") from exc

    added, removed, modified, unparsed = _diff_symbols(before, after, changed)
    added_edges, removed_edges = _diff_edges(before, after, changed, unparsed)
    result = {
        "repository_id": 0,
        "base_ref": base.label,
        "head_ref": head.label,
        "files_changed": len(changed),
        "changed_files": changed,
        "added_symbols": added,
        "removed_symbols": removed,
        "modified_symbols": modified,
        "added_edges": added_edges,
        "removed_edges": removed_edges,
        "affected_pages": _affected_pages(before, after, changed),
    }
    return {**result, "pr_markdown": _pr_markdown(result, after, unparsed)}
