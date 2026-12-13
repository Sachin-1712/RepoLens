"""Index, question, diff and document local repositories from the command line."""

import argparse
import contextlib
import json
import os
import re
import sqlite3
import sys
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Tuple

if TYPE_CHECKING:
    from app.services.local_store import LocalWorkspaceStore

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_WORKSPACE = ".cache/workspace"
WORKSPACE_VARIABLES = ("REPOLENS_LOCAL_WORKSPACE_DIR", "LOCAL_WORKSPACE_DIR")


class CLIError(Exception):
    """A problem the user can fix, reported without a traceback."""


# ── Shared helpers ───────────────────────────────────────

def default_workspace() -> str:
    return next(filter(None, map(os.environ.get, WORKSPACE_VARIABLES)), DEFAULT_WORKSPACE)


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def _print_json(data: Any) -> None:
    print(json.dumps(data, indent=2, default=str))


def _directory(value: str) -> Path:
    path = Path(value).expanduser().resolve()
    if not value.strip() or not path.is_dir():
        raise CLIError(f"Not a directory: {value}")
    return path


def _database(workspace: str) -> Path:
    from app.services.local_store import DATABASE_NAME

    return Path(workspace).expanduser().resolve() / DATABASE_NAME


def _open_store(workspace: str, create: bool = False) -> Optional["LocalWorkspaceStore"]:
    """Open the workspace; reading commands never create one as a side effect."""
    from app.services.local_store import LocalWorkspaceStore

    database = _database(workspace)
    if not create and not database.is_file():
        return None
    return LocalWorkspaceStore(database)


def _repositories(store: Optional["LocalWorkspaceStore"]) -> List[Dict[str, Any]]:
    return store.list_repositories(limit=sys.maxsize)["repositories"] if store else []


def _resolve(
    reference: str, workspace: str
) -> Tuple["LocalWorkspaceStore", Dict[str, Any]]:
    """Find a repository by ID, then by exact name, then by name ignoring case."""
    store = _open_store(workspace)
    repositories = _repositories(store)
    if not repositories:
        raise CLIError(
            f"No repositories are indexed in {_database(workspace).parent}. "
            "Run `repolens index <path>` first."
        )
    matches = (
        [repo for repo in repositories if str(repo["id"]) == reference]
        or [repo for repo in repositories if repo["name"] == reference]
        or [repo for repo in repositories if repo["name"].lower() == reference.lower()]
    )
    if not matches:
        known = ", ".join(f"{repo['name']} ({repo['id']})" for repo in reversed(repositories))
        raise CLIError(f"Unknown repository: {reference}. Indexed: {known}")
    if len(matches) > 1:
        options = "; ".join(f"{repo['id']} = {repo['local_path']}" for repo in matches)
        raise CLIError(f"Several repositories are named {reference}. Use an ID: {options}")
    return store, matches[0]


def _import_feature(module: str, feature: str) -> Any:
    """Import an optional service, explaining its absence instead of crashing."""
    import importlib

    name = f"app.services.{module}"
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if exc.name != name:
            raise
        raise CLIError(f"{feature} is not available in this build ({name} is missing).") from exc


def _short(sha: Optional[str]) -> str:
    return sha[:8] if sha else "-"


# ── index / list ─────────────────────────────────────────

def cmd_index(args: argparse.Namespace) -> int:
    path = _directory(args.path)
    store = _open_store(args.workspace, create=True)
    repo = store.index_local_repo(path, name=args.name, use_embeddings=args.embeddings)
    if args.json:
        _print_json(repo)
        return 0
    scope = repo["indexed_scope"]
    print(f"Indexed {repo['name']} (id {repo['id']})")
    print(f"  Path:      {repo['local_path']}")
    print(f"  Revision:  {repo['branch']} @ {_short(repo['commit_sha'])}")
    print(f"  Files:     {repo['total_files']} indexed, {scope['skipped_files']} skipped")
    print(f"  Lines:     {repo['total_lines']}")
    if scope.get("uncommitted_files"):
        print(f"  Modified:  {scope['uncommitted_files']} files differ from the commit")
    print(f"  Workspace: {store.db_path.parent}")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    rows = [
        {
            "id": repo["id"],
            "name": repo["name"],
            "branch": repo["branch"],
            "commit_sha": repo["commit_sha"],
            "files": repo["total_files"],
            "lines": repo["total_lines"],
        }
        for repo in reversed(_repositories(_open_store(args.workspace)))
    ]
    if args.json:
        _print_json(rows)
    elif not rows:
        print("No repositories indexed. Run `repolens index <path>` to add one.")
    else:
        table = [("ID", "NAME", "BRANCH", "COMMIT", "FILES", "LINES")] + [
            (str(row["id"]), row["name"], row["branch"], _short(row["commit_sha"]),
             str(row["files"]), str(row["lines"]))
            for row in rows
        ]
        widths = [max(map(len, column)) for column in zip(*table)]
        for line in table:
            print("  ".join(cell.ljust(width) for cell, width in zip(line, widths)).rstrip())
    return 0


# ── serve / mcp ──────────────────────────────────────────

def _repo_spec(spec: str) -> Tuple[Optional[str], Path]:
    """Split [NAME=]PATH; a directory whose own name contains "=" wins."""
    name, separator, location = spec.partition("=")
    if separator and not Path(spec).expanduser().is_dir():
        return name.strip() or None, _directory(location)
    return None, _directory(spec)


def cmd_serve(args: argparse.Namespace) -> int:
    targets = [_repo_spec(spec) for spec in args.repo]  # reject typos before indexing
    workspace = Path(args.workspace).expanduser().resolve()
    os.environ["ENABLE_LOCAL_STORE"] = "true"
    os.environ["LOCAL_WORKSPACE_DIR"] = str(workspace)
    from app.services.local_store import get_local_store

    store = get_local_store()
    for name, path in targets:
        repo = store.index_local_repo(path, name=name)
        print(f"Indexed {repo['name']} (id {repo['id']}): {repo['total_files']} files")
    print(f"Serving {workspace} at http://{args.host}:{args.port}", flush=True)

    import uvicorn

    uvicorn.run("app.main:app", host=args.host, port=args.port)
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from app import mcp_server

    workspace = str(Path(args.workspace).expanduser().resolve())
    previous = sys.argv
    sys.argv = ["repolens mcp", "--workspace", workspace]
    try:
        mcp_server.main()
    finally:
        sys.argv = previous
    return 0


# ── ask ──────────────────────────────────────────────────

def cmd_ask(args: argparse.Namespace) -> int:
    if not args.question.strip():
        raise CLIError("The question is empty.")
    store, repo = _resolve(args.repository, args.workspace)
    result = store.answer_question(repo["id"], args.question, top_k=args.top_k)
    if args.json:
        _print_json(result)
        return 0
    print(result["answer"])
    if result["sources"]:
        print("\nCitations:")
    for number, source in enumerate(result["sources"], 1):
        symbol = f"  {source['symbol_name']}" if source["symbol_name"] else ""
        status = "verified" if source["verified"] else "unverified"
        revision = _short(source["commit_sha"]) if source["commit_sha"] else "working copy"
        print(
            f"  [{number}] {source['file']}:L{source['line_start']}-L{source['line_end']}"
            f"{symbol}  ({status}, {revision}, relevance {source['relevance_score']:.2f})"
        )
    print(f"\n{repo['name']} (id {repo['id']}) | model: {result['model_used']}")
    return 0


# ── diff ─────────────────────────────────────────────────

def _git_root(path: Path) -> Path:
    import git

    try:
        with git.Repo(path, search_parent_directories=True) as repository:
            root = repository.working_tree_dir
    except git.GitError as exc:
        raise CLIError(f"Not a Git repository: {path}") from exc
    if root is None:
        raise CLIError(f"A bare repository has no working tree to compare: {path}")
    return Path(root)


def _print_diff(diff: Dict[str, Any]) -> None:
    print(f"{diff['base_ref']} -> {diff['head_ref']}: {diff['files_changed']} files changed")
    for title, key, sign in (
        ("Added symbols", "added_symbols", "+"),
        ("Removed symbols", "removed_symbols", "-"),
        ("Modified symbols", "modified_symbols", "~"),
    ):
        if diff[key]:
            print(f"\n{title} ({len(diff[key])})")
        for change in diff[key]:
            line = f":L{change['line_start']}" if change.get("line_start") else ""
            print(f"  {sign} {change['symbol_name']} [{change['kind']}] {change['file_path']}{line}")
    for title, key, sign in (
        ("Added dependencies", "added_edges", "+"),
        ("Removed dependencies", "removed_edges", "-"),
    ):
        if diff[key]:
            print(f"\n{title} ({len(diff[key])})")
        for edge in diff[key]:
            print(f"  {sign} {edge['source']} -> {edge['target']}")
    if diff["affected_pages"]:
        print(f"\nAffected pages: {', '.join(page['title'] for page in diff['affected_pages'])}")


def cmd_diff(args: argparse.Namespace) -> int:
    path = _directory(args.path)
    git_diff = _import_feature("git_diff", "Semantic diff")
    root = _git_root(path)
    from git.exc import GitError, ODBError

    try:
        diff = git_diff.build_semantic_diff(root, base_ref=args.base, head_ref=args.head)
    except (GitError, ODBError, ValueError, LookupError) as exc:
        raise CLIError(f"Cannot compare these revisions: {exc}") from exc
    if args.json:
        _print_json(diff)
    elif args.markdown:
        print(diff["pr_markdown"].rstrip())
    else:
        _print_diff(diff)
    return 0


# ── export ───────────────────────────────────────────────

WINDOWS_RESERVED = re.compile(r"(?i)(?:con|prn|aux|nul|com\d|lpt\d)(?=\.|$)")


def _page_path(slug: str) -> PurePosixPath:
    """Turn a page slug into a file path that stays inside the pages directory."""
    parts = []
    for part in re.split(r"[/\\]+", slug):
        part = re.sub(r"[^\w.-]+", "-", part).strip(".")
        if part:
            parts.append(f"_{part}" if WINDOWS_RESERVED.match(part) else part)
    return PurePosixPath("pages", *parts[:-1], f"{parts[-1] if parts else 'page'}.md")


def _provenance(repo: Dict[str, Any]) -> str:
    return f"_{repo['name']} | {repo['branch']} @ {_short(repo['commit_sha'])}_"


def _mermaid(diagram: Optional[str]) -> List[str]:
    return ["```mermaid", diagram.strip(), "```", ""] if diagram and diagram.strip() else []


def _render_overview(
    overview: Dict[str, Any], repo: Dict[str, Any], pages: List[Tuple[Dict[str, Any], PurePosixPath]]
) -> str:
    lines = [f"# {repo['name']}", "", _provenance(repo), "", f"> {overview['headline']}", "",
             overview["overview_markdown"].strip(), ""]
    diagram = _mermaid(overview["architecture_mermaid"])
    if diagram:
        lines += ["## Architecture diagram", "", *diagram]
    if pages:
        lines += ["## Pages", ""]
        lines += [f"- [{page['title']}]({path}): {page['summary']}" for page, path in pages]
    return "\n".join(lines).rstrip() + "\n"


def _render_page(page: Dict[str, Any], repo: Dict[str, Any]) -> str:
    lines = [f"# {page['title']}", "", _provenance(repo), "", page["narrative_markdown"].strip(), ""]
    diagram = _mermaid(page.get("mermaid_diagram"))
    if diagram:
        lines += ["## Diagram", "", *diagram]
    if page["citations"]:
        lines += ["## Citations", ""]
        for citation in page["citations"]:
            symbol = f" `{citation['symbol_name']}`" if citation.get("symbol_name") else ""
            lines.append(
                f"- `{citation['file_path']}:L{citation['line_start']}-L{citation['line_end']}`{symbol}"
            )
    return "\n".join(lines).rstrip() + "\n"


def cmd_export(args: argparse.Namespace) -> int:
    wiki = _import_feature("wiki", "Wiki export")
    diagrams = _import_feature("diagrams", "Diagram export")
    store, repo = _resolve(args.repository, args.workspace)
    out = Path(args.out).expanduser().resolve()
    sources = {row["file_path"]: row["content"] for row in store.get_source_files(repo["id"])}
    chunks = store.get_chunks(repo["id"])

    # Everything is rendered before the first write, so a failure leaves no partial export.
    overview = wiki.build_wiki_overview(repo, sources, chunks)
    files: Dict[PurePosixPath, str] = {}
    pages, taken = [], set()
    for summary in overview["pages"]:
        page = wiki.build_wiki_page(summary["slug"], repo, sources, chunks)
        if page is None:
            continue
        base = path = _page_path(summary["slug"])
        suffix = 2
        while str(path).lower() in taken:  # distinct slugs can clean up to one file name
            path = base.with_name(f"{base.stem}-{suffix}.md")
            suffix += 1
        taken.add(str(path).lower())
        files[path] = _render_page(page, repo)
        pages.append((summary, path))
    files[PurePosixPath("OVERVIEW.md")] = _render_overview(overview, repo, pages)
    commit = repo["commit_sha"]
    for name, diagram in (
        ("class", diagrams.build_class_diagram(sources, commit_sha=commit)),
        ("sequence", diagrams.build_sequence_diagram(sources, commit_sha=commit)),
    ):
        files[PurePosixPath("diagrams", f"{name}.mmd")] = diagram["mermaid"].rstrip() + "\n"

    for path, content in files.items():
        target = out / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="\n")
    written = sorted(map(str, files))
    if args.json:
        _print_json({"repository_id": repo["id"], "repository_name": repo["name"],
                     "commit_sha": commit, "out": str(out), "files": written})
    else:
        print(f"Exported {repo['name']} (id {repo['id']}) to {out}")
        for path in written:
            print(f"  {path}")
    return 0


# ── eval ─────────────────────────────────────────────────

def cmd_eval(args: argparse.Namespace) -> int:
    from eval import run_eval

    argv = ["--repos-dir", str(Path(args.repos_dir).expanduser().resolve()), "--mode", args.mode]
    if args.clone_missing:
        argv.append("--clone-missing")
    # The dataset and report paths in run_eval are relative to the RepoLens checkout.
    with contextlib.chdir(ROOT):
        return run_eval.main(argv)


# ── Parser ───────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="repolens", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    workspace = argparse.ArgumentParser(add_help=False)
    workspace.add_argument(
        "--workspace", metavar="DIR", default=default_workspace(),
        help="directory holding the local index (default: %(default)s)",
    )
    as_json = argparse.ArgumentParser(add_help=False)
    as_json.add_argument("--json", action="store_true", help="print machine-readable JSON")

    def command(name: str, handler: Any, summary: str, *parents: argparse.ArgumentParser,
                details: str = "") -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=summary, description=f"{summary}. {details}".strip(),
                                  parents=parents)
        sub.set_defaults(handler=handler)
        return sub

    sub = command("index", cmd_index, "Index a local directory", workspace, as_json,
                  details="Running it again updates the existing index.")
    sub.add_argument("path", help="repository or source directory; it is only read")
    sub.add_argument("--name", help="display name (default: the directory name)")
    sub.add_argument("--embeddings", action="store_true",
                     help="also rank with local embeddings (downloads a model on first use)")

    command("list", cmd_list, "List indexed repositories", workspace, as_json)

    sub = command("serve", cmd_serve, "Serve the web workspace", workspace)
    sub.add_argument("--repo", action="extend", nargs="+", default=[], metavar="[NAME=]PATH",
                     help="index these directories before serving")
    sub.add_argument("--host", default="127.0.0.1")
    sub.add_argument("--port", type=int, default=8000)

    sub = command("ask", cmd_ask, "Answer a question with cited source lines", workspace, as_json,
                  details="Cited code is sent to Gemini when a key or project is configured; "
                          "otherwise everything stays on this machine.")
    sub.add_argument("repository", metavar="repo_id_or_name")
    sub.add_argument("question")
    sub.add_argument("--top-k", type=_positive, default=5, metavar="N",
                     help="number of citations to retrieve (default: 5)")

    sub = command("diff", cmd_diff, "Compare symbols and imports between Git revisions")
    sub.add_argument("path", help="any directory inside a Git repository")
    sub.add_argument("--base", metavar="REF", help="revision to compare from")
    sub.add_argument("--head", metavar="REF",
                     help="revision to compare to; WORKING means uncommitted files")
    output = sub.add_mutually_exclusive_group()
    output.add_argument("--markdown", action="store_true", help="print a pull request description")
    output.add_argument("--json", action="store_true", help="print machine-readable JSON")

    sub = command("export", cmd_export, "Write the Wiki and diagrams to files", workspace, as_json,
                  details="Existing files with the same names are overwritten.")
    sub.add_argument("repository", metavar="repo_id_or_name")
    sub.add_argument("--out", required=True, metavar="DIR", help="directory to write to")

    command("mcp", cmd_mcp, "Start the MCP server on standard input/output", workspace)

    sub = command("eval", cmd_eval, "Run the citation-accuracy benchmark",
                  details="Overwrites eval/results.json and eval/RESULTS.md.")
    sub.add_argument("--repos-dir", default=".cache", metavar="DIR",
                     help="directory holding the benchmark clones (default: .cache)")
    sub.add_argument("--clone-missing", action="store_true", help="clone any that are absent")
    sub.add_argument("--mode", choices=("both", "baseline", "evidence"), default="both")
    return parser


def _fail(message: object) -> int:
    print(f"error: {message}", file=sys.stderr)
    return 1


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # legacy Windows code pages cannot print all source
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except KeyboardInterrupt:
        return 130
    except (CLIError, OSError, RuntimeError) as exc:
        return _fail(exc)
    except sqlite3.Error as exc:
        return _fail(f"The workspace index cannot be used: {exc}")


if __name__ == "__main__":
    raise SystemExit(main())
