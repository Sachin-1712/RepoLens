"""
Local workspace store – the whole evidence pipeline on one SQLite file.

Indexes repositories that already exist on disk, without Postgres or Docker.
Repositories are only ever read; all state lives in the database.
"""

import asyncio
import json
import logging
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path, PureWindowsPath
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple, Union
from urllib.parse import urlsplit, urlunsplit

import git

from app.config import settings
from app.services.architecture import (
    build_architecture_graph,
    build_indexed_scope,
    build_module_doc,
    build_repository_docs,
)
from app.services.chunking import ChunkingService, CodeChunkData
from app.services.evidence import (
    normalize_repo_path,
    slice_source_lines,
    split_source_lines,
    verify_citation_span,
)
from app.services.ingestion import IngestionService
from app.services.reindexer import compute_file_sha256, diff_file_hashes, needs_reindex
from app.services.retrieval import EvidenceRetriever, RetrievalCandidate

logger = logging.getLogger(__name__)

DEFAULT_WORKSPACE_DIR = ".cache/workspace"
DATABASE_NAME = "workspace.db"
MAX_CONTEXT_CHARS = 12_000  # per cited span sent to a generative model

SCHEMA = """
CREATE TABLE IF NOT EXISTS repositories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    repo_url TEXT NOT NULL,
    branch TEXT NOT NULL,
    description TEXT,
    status TEXT NOT NULL,
    local_path TEXT NOT NULL UNIQUE,
    use_embeddings INTEGER NOT NULL,
    commit_sha TEXT,
    indexed_scope TEXT NOT NULL,
    generation INTEGER NOT NULL,
    analyzed_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS source_files (
    repository_id INTEGER NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
    file_path TEXT NOT NULL,
    content TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    line_count INTEGER NOT NULL,
    language TEXT NOT NULL,
    at_commit INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (repository_id, file_path)
);
CREATE TABLE IF NOT EXISTS code_chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repository_id INTEGER NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
    file_path TEXT NOT NULL,
    chunk_text TEXT NOT NULL,
    chunk_type TEXT NOT NULL,
    line_start INTEGER NOT NULL,
    line_end INTEGER NOT NULL,
    language TEXT NOT NULL,
    symbol_name TEXT,
    parent_symbol TEXT,
    signature TEXT,
    docstring TEXT
);
CREATE INDEX IF NOT EXISTS ix_code_chunks_file ON code_chunks(repository_id, file_path);
CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repository_id INTEGER NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    confidence_score REAL NOT NULL,
    sources TEXT NOT NULL,
    model_used TEXT NOT NULL,
    processing_time_ms INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_questions_repository ON questions(repository_id);
"""

CHUNK_COLUMNS = (
    "file_path", "chunk_text", "chunk_type", "line_start", "line_end", "language",
    "symbol_name", "parent_symbol", "signature", "docstring",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── Git metadata ─────────────────────────────────────────

def _origin_url(repo_path: Path) -> Optional[str]:
    """Return the origin remote without any embedded credentials."""
    try:
        with git.Repo(repo_path) as repository:
            url = repository.remotes.origin.url
    except (git.GitError, OSError, ValueError, AttributeError):
        return None
    parts = urlsplit(url)
    if parts.scheme in ("http", "https"):
        host = parts.netloc.rpartition("@")[2]
        return urlunsplit((parts.scheme, host, parts.path, "", ""))
    return url


def _active_branch(repo_path: Path) -> Optional[str]:
    try:
        with git.Repo(repo_path) as repository:
            return repository.active_branch.name
    except (git.GitError, OSError, ValueError, TypeError):
        return None  # not a repository, or a detached HEAD


def _paths_at_head(repo_path: Path) -> Set[str]:
    """Return files whose working copy is identical to the HEAD commit."""
    try:
        with git.Repo(repo_path) as repository:
            tracked = repository.git.ls_tree("-r", "-z", "--name-only", "HEAD")
            changed = repository.git.diff("-z", "--name-only", "--no-renames", "HEAD")
    except (git.GitError, OSError, ValueError):
        return set()
    return set(tracked.split("\0")) - set(changed.split("\0"))


# ── Store ────────────────────────────────────────────────

class LocalWorkspaceStore:
    """
    SQLite-backed repositories, source snapshots, chunks, and question history.

    Methods return plain dictionaries shaped like the REST responses, or None when
    the repository, file, or question does not exist. Instances are thread-safe.
    """

    def __init__(self, db_path: Union[str, Path]):
        path = Path(db_path)
        if path.is_dir():
            path = path / DATABASE_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = path
        self._write_lock = threading.RLock()
        self._cache_lock = threading.Lock()
        # (repository id, kind) -> (index generation, derived value)
        self._cache: Dict[Tuple[int, str], Tuple[int, Any]] = {}
        with self._connect() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Open a short-lived connection; commit on success, roll back on error."""
        db = sqlite3.connect(self.db_path, timeout=30)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db
        finally:
            db.close()

    def _row(self, repo_id: int) -> Optional[sqlite3.Row]:
        with self._connect() as db:
            return db.execute(
                "SELECT * FROM repositories WHERE id = ?", (repo_id,)
            ).fetchone()

    def _cached(self, repo: sqlite3.Row, kind: str, build: Callable[[], Any]) -> Any:
        """Reuse a derived value until the repository is re-indexed."""
        key = (repo["id"], kind)
        with self._cache_lock:
            generation, value = self._cache.get(key, (None, None))
        if generation != repo["generation"]:
            value = build()
            with self._cache_lock:
                self._cache[key] = (repo["generation"], value)
        return value

    # ── Indexing ─────────────────────────────────────────

    @staticmethod
    def _read_sources(root: Path) -> Tuple[Dict[str, str], int]:
        files, skipped = IngestionService.discover_with_scope(str(root))
        sources = {}
        for path in files:
            content = IngestionService.read_file_safe(path)
            if content is None:
                skipped += 1
            else:
                sources[path.relative_to(root).as_posix()] = content
        return sources, skipped

    def index_local_repo(
        self,
        repo_path: Union[str, Path],
        name: Optional[str] = None,
        repo_url: Optional[str] = None,
        branch: str = "main",
        use_embeddings: bool = False,
    ) -> Dict[str, Any]:
        """
        Index a directory, or bring its existing index up to date.

        Returns the repository. Files that Git reports as modified or untracked
        are indexed but never cited at the commit they differ from.
        """
        root = Path(repo_path).expanduser().resolve()
        if not root.is_dir():
            raise NotADirectoryError(f"Not a directory: {root}")
        with self._write_lock:
            sources, skipped = self._read_sources(root)
            now = _now()
            with self._connect() as db:
                existing = db.execute(
                    "SELECT * FROM repositories WHERE local_path = ?", (str(root),)
                ).fetchone()
                values = {
                    "name": name or (existing["name"] if existing else root.name),
                    "repo_url": repo_url or _origin_url(root) or root.as_uri(),
                    "branch": branch if branch != "main" else _active_branch(root) or branch,
                    "use_embeddings": int(use_embeddings),
                }
                if existing:
                    repo_id = existing["id"]
                    db.execute(
                        "UPDATE repositories SET name = :name, repo_url = :repo_url, "
                        "branch = :branch, use_embeddings = :use_embeddings, "
                        "generation = generation + 1 WHERE id = :id",
                        {**values, "id": repo_id},
                    )
                else:
                    repo_id = db.execute(
                        "INSERT INTO repositories (name, repo_url, branch, status, local_path, "
                        "use_embeddings, indexed_scope, generation, analyzed_at, created_at, "
                        "updated_at) VALUES (:name, :repo_url, :branch, 'ready', :local_path, "
                        ":use_embeddings, '{}', 0, :now, :now, :now)",
                        {**values, "local_path": str(root), "now": now},
                    ).lastrowid
                self._apply_snapshot(db, repo_id, root, sources, skipped)
        return self.get_repository(repo_id)

    def sync_repo(self, repo_id: int, force: bool = False) -> Dict[str, Any]:
        """
        Re-index only the files that changed on disk since the last index.

        If the directory cannot be read the previous index is kept and the result
        has status "failed". Raises LookupError for an unknown repository.
        """
        with self._write_lock:
            repo = self._row(repo_id)
            if repo is None:
                raise LookupError(f"Repository {repo_id} not found")
            result = {
                "repository_id": repo_id,
                "status": "ready",
                "commit_sha": repo["commit_sha"],
                "previous_commit_sha": repo["commit_sha"],
                "changed_files": 0,
                "added_files": 0,
                "deleted_files": 0,
                "unchanged_files": 0,
                "reindexed": False,
                "message": "",
                "job_id": None,
            }
            root = Path(repo["local_path"])
            try:
                if not root.is_dir():
                    raise NotADirectoryError("The repository directory no longer exists.")
                sources, skipped = self._read_sources(root)
            except (OSError, RuntimeError) as exc:
                logger.warning("Cannot sync repository %s: %s", repo_id, exc)
                return {
                    **result,
                    "status": "failed",
                    "message": f"{exc} The previous index was kept.",
                }
            with self._connect() as db:
                result.update(self._apply_snapshot(db, repo_id, root, sources, skipped, force))
            return result

    def _apply_snapshot(
        self,
        db: sqlite3.Connection,
        repo_id: int,
        root: Path,
        sources: Dict[str, str],
        skipped: int,
        force: bool = False,
    ) -> Dict[str, Any]:
        """Replace the rows of changed files and record the indexed revision."""
        stored_commit = db.execute(
            "SELECT commit_sha FROM repositories WHERE id = ?", (repo_id,)
        ).fetchone()["commit_sha"]
        stored = {
            row["file_path"]: row["sha256"]
            for row in db.execute(
                "SELECT file_path, sha256 FROM source_files WHERE repository_id = ?", (repo_id,)
            )
        }
        hashes = {path: compute_file_sha256(content) for path, content in sources.items()}
        diff = diff_file_hashes(stored, hashes)
        stale = list(stored) if force else diff.modified + diff.deleted
        fresh = sorted(sources) if force else diff.added + diff.modified

        keys = [(repo_id, path) for path in stale]
        db.executemany("DELETE FROM code_chunks WHERE repository_id = ? AND file_path = ?", keys)
        db.executemany("DELETE FROM source_files WHERE repository_id = ? AND file_path = ?", keys)
        for path in fresh:
            content = sources[path]
            language = ChunkingService.detect_language(path)
            db.execute(
                "INSERT INTO source_files (repository_id, file_path, content, sha256, "
                "line_count, language) VALUES (?, ?, ?, ?, ?, ?)",
                (repo_id, path, content, hashes[path],
                 len(split_source_lines(content)), language),
            )
            db.executemany(
                f"INSERT INTO code_chunks (repository_id, {', '.join(CHUNK_COLUMNS)}) "
                f"VALUES (?{', ?' * len(CHUNK_COLUMNS)})",
                [
                    (repo_id, *(getattr(chunk, column) for column in CHUNK_COLUMNS))
                    for chunk in ChunkingService.chunk_content(path, content, language)
                ],
            )

        head = IngestionService.get_head_commit_sha(str(root))
        at_head = _paths_at_head(root) if head else set()
        db.executemany(
            "UPDATE source_files SET at_commit = ? WHERE repository_id = ? AND file_path = ?",
            [(int(path in at_head), repo_id, path) for path in sources],
        )

        # Outside Git there is no revision to compare, only file hashes.
        moved = needs_reindex(stored_commit, head) if head else stored_commit is not None
        reindexed = force or diff.has_changes or moved
        scope = build_indexed_scope(sources, skipped)
        if head:
            scope["uncommitted_files"] = sum(path not in at_head for path in sources)
        now = _now()
        db.execute(
            "UPDATE repositories SET commit_sha = ?, indexed_scope = ?, "
            "generation = generation + ?, analyzed_at = ?, updated_at = ? WHERE id = ?",
            (head, json.dumps(scope), int(reindexed), now, now, repo_id),
        )
        return {
            "commit_sha": head,
            "changed_files": len(diff.modified),
            "added_files": len(diff.added),
            "deleted_files": len(diff.deleted),
            "unchanged_files": len(diff.unchanged),
            "reindexed": reindexed,
            "message": (
                f"Indexed {len(fresh)} files and removed {len(diff.deleted)}."
                if reindexed else "Already up to date."
            ),
        }

    # ── Repositories ─────────────────────────────────────

    @staticmethod
    def _repository(row: sqlite3.Row) -> Dict[str, Any]:
        scope = json.loads(row["indexed_scope"])
        return {
            "id": row["id"],
            "name": row["name"],
            "repo_url": row["repo_url"],
            "branch": row["branch"],
            "status": row["status"],
            "description": row["description"],
            "local_path": row["local_path"],
            "commit_sha": row["commit_sha"],
            "indexed_scope": scope,
            "total_files": scope.get("indexed_files", 0),
            "total_lines": scope.get("total_lines", 0),
            "languages": scope.get("languages", {}),
            "analyzed_at": row["analyzed_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_repositories(
        self,
        status_filter: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 20,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """List repositories, newest first, optionally matching a name or URL."""
        where, values = "1", []
        if status_filter:
            where += " AND status = ?"
            values.append(status_filter)
        if search:
            where += " AND (instr(lower(name), ?) OR instr(lower(repo_url), ?))"
            values += [search.lower()] * 2
        with self._connect() as db:
            total = db.execute(
                f"SELECT COUNT(*) FROM repositories WHERE {where}", values
            ).fetchone()[0]
            rows = db.execute(
                f"SELECT * FROM repositories WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?",
                [*values, limit, offset],
            ).fetchall()
        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "repositories": [self._repository(row) for row in rows],
        }

    def get_repository(self, repo_id: int) -> Optional[Dict[str, Any]]:
        row = self._row(repo_id)
        return self._repository(row) if row else None

    def delete_repository(self, repo_id: int) -> Optional[Dict[str, Any]]:
        """Forget a repository's index and questions. Files on disk are untouched."""
        with self._write_lock, self._connect() as db:
            deleted = {
                table: db.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE repository_id = ?", (repo_id,)
                ).fetchone()[0]
                for table in ("code_chunks", "questions", "source_files")
            }
            if not db.execute("DELETE FROM repositories WHERE id = ?", (repo_id,)).rowcount:
                return None
        with self._cache_lock:
            for key in [key for key in self._cache if key[0] == repo_id]:
                del self._cache[key]
        return {
            "message": "Repository and all associated data deleted successfully",
            "repository_id": repo_id,
            "deleted_items": deleted,
        }

    # ── Source ───────────────────────────────────────────

    def get_source_files(self, repo_id: int) -> List[Dict[str, Any]]:
        """Return every indexed file with its content, sorted by path."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT file_path, content, sha256, line_count, language "
                "FROM source_files WHERE repository_id = ? ORDER BY file_path",
                (repo_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def _sources(self, repo_id: int) -> Dict[str, str]:
        return {row["file_path"]: row["content"] for row in self.get_source_files(repo_id)}

    def get_file_content(
        self,
        repo_id: int,
        file_path: str,
        start_line: int = 1,
        end_line: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Return exact stored lines, at most 400 per call.

        ``commit_sha`` is None when the indexed copy differs from the commit.
        Raises ValueError for paths outside the repository and invalid ranges.
        """
        parsed = PureWindowsPath(file_path)  # also understands POSIX paths
        if not file_path.strip() or parsed.anchor or ".." in parsed.parts:
            raise ValueError("Expected a relative repository path")
        if start_line < 1 or (end_line is not None and end_line < start_line):
            raise ValueError("Invalid line range")
        path = normalize_repo_path(file_path)
        with self._connect() as db:
            row = db.execute(
                "SELECT f.content, f.language, f.at_commit, r.commit_sha FROM source_files f "
                "JOIN repositories r ON r.id = f.repository_id "
                "WHERE f.repository_id = ? AND f.file_path = ?",
                (repo_id, path),
            ).fetchone()
        if row is None:
            return None
        span = slice_source_lines(row["content"], start_line, end_line)
        return {
            "repository_id": repo_id,
            "file_path": path,
            "language": row["language"],
            "commit_sha": row["commit_sha"] if row["at_commit"] else None,
            **span,
            "symbols": build_module_doc(path, row["content"])["symbols"],
            # An empty file is faithfully shown as empty; a missing range is not evidence.
            "verified": bool(span["lines"]) or span["total_lines"] == 0,
        }

    def get_chunks(self, repo_id: int) -> List[Dict[str, Any]]:
        """Return every chunk in file and line order."""
        with self._connect() as db:
            rows = db.execute(
                f"SELECT id, {', '.join(CHUNK_COLUMNS)} FROM code_chunks "
                "WHERE repository_id = ? ORDER BY file_path, line_start, id",
                (repo_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    # ── Docs & architecture ──────────────────────────────

    def get_docs(self, repo_id: int) -> Optional[Dict[str, Any]]:
        repo = self._row(repo_id)
        if repo is None:
            return None
        docs = self._cached(repo, "docs", lambda: build_repository_docs(
            self._sources(repo_id), commit_sha=repo["commit_sha"]
        ))
        return {
            **docs,
            "repository_id": repo_id,
            "repository_name": repo["name"],
            "indexed_scope": json.loads(repo["indexed_scope"]),
        }

    def get_architecture(self, repo_id: int) -> Optional[Dict[str, Any]]:
        repo = self._row(repo_id)
        if repo is None:
            return None
        graph = self._cached(repo, "architecture", lambda: build_architecture_graph(
            self._sources(repo_id), commit_sha=repo["commit_sha"]
        ))
        return {**graph, "repository_id": repo_id, "repository_name": repo["name"]}

    # ── Search & questions ───────────────────────────────

    def _retriever(self, repo: sqlite3.Row) -> EvidenceRetriever:
        def build() -> EvidenceRetriever:
            chunks = [
                CodeChunkData(**{column: row[column] for column in CHUNK_COLUMNS})
                for row in self.get_chunks(repo["id"])
            ]
            return EvidenceRetriever(
                chunks, self._sources(repo["id"]), bool(repo["use_embeddings"])
            )

        return self._cached(repo, "retriever", build)

    def _pinned_files(self, repo_id: int) -> Set[str]:
        """Return files whose indexed content matches the recorded commit."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT file_path FROM source_files WHERE repository_id = ? AND at_commit = 1",
                (repo_id,),
            ).fetchall()
        return {row["file_path"] for row in rows}

    def _citation(
        self, hit: RetrievalCandidate, commit_sha: Optional[str], pinned: Set[str]
    ) -> Dict[str, Any]:
        return {
            "line_start": hit.line_start,
            "line_end": hit.line_end,
            "relevance_score": round(hit.score, 3),
            "snippet": hit.snippet,
            "symbol_name": hit.symbol_name,
            "commit_sha": commit_sha if hit.file_path in pinned else None,
            "verified": hit.verified,
            "evidence_type": hit.evidence_type,
        }

    def search_code(
        self, repo_id: int, query: str, top_k: int = 5
    ) -> Optional[Dict[str, Any]]:
        """Rank verified spans for a query."""
        repo = self._row(repo_id)
        if repo is None:
            return None
        hits = self._retriever(repo).search(query, top_k=top_k)
        pinned = self._pinned_files(repo_id)
        return {
            "repository_id": repo_id,
            "commit_sha": repo["commit_sha"],
            "query": query,
            "count": len(hits),
            "results": [
                {
                    "file_path": hit.file_path,
                    **self._citation(hit, repo["commit_sha"], pinned),
                    "chunk_type": hit.chunk_type,
                    "language": hit.language,
                    "signature": hit.signature,
                    "docstring": hit.docstring,
                }
                for hit in hits
            ],
        }

    def answer_question(
        self, repo_id: int, question: str, top_k: int = 5
    ) -> Optional[Dict[str, Any]]:
        """
        Answer from retrieved evidence and record the exchange.

        With a configured Gemini model the evidence is summarised by it; otherwise
        the answer lists the evidence itself. ``confidence_score`` is the retrieval
        relevance of the best span, not the probability that the answer is right.
        """
        started = time.perf_counter()
        repo = self._row(repo_id)
        if repo is None:
            return None
        retriever = self._retriever(repo)
        hits = retriever.search(question, top_k=top_k)
        answer, model = self._compose_answer(question, hits, retriever.sources)
        pinned = self._pinned_files(repo_id)
        sources = [
            {"file": hit.file_path, **self._citation(hit, repo["commit_sha"], pinned)}
            for hit in hits
        ]
        with self._write_lock, self._connect() as db:
            question_id = db.execute(
                "INSERT INTO questions (repository_id, question, answer, confidence_score, "
                "sources, model_used, processing_time_ms, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (repo_id, question, answer, round(hits[0].score, 3) if hits else 0.0,
                 json.dumps(sources), model,
                 int((time.perf_counter() - started) * 1000), _now()),
            ).lastrowid
        return self.get_question(question_id)

    def _compose_answer(
        self, question: str, hits: List[RetrievalCandidate], sources: Dict[str, str]
    ) -> Tuple[str, str]:
        """Return the answer text and the model that wrote it."""
        if not hits:
            return (
                "Insufficient evidence found in the indexed repository to answer "
                "this question.",
                "none",
            )
        if settings.GEMINI_API_KEY or settings.GCP_PROJECT:
            generated = self._generate(question, hits, sources)
            if generated:
                return generated
        lines = ["No generative model was used. The most relevant code is:", ""]
        for hit in hits:
            line = f"- `{hit.file_path}:L{hit.line_start}-L{hit.line_end}`"
            if hit.symbol_name:
                line += f" `{hit.signature or hit.symbol_name}`"
            if hit.docstring:
                line += " – " + hit.docstring.strip().partition("\n")[0]
            lines.append(line)
        return "\n".join(lines), "extractive-evidence"

    @staticmethod
    def _generate(
        question: str, hits: List[RetrievalCandidate], sources: Dict[str, str]
    ) -> Optional[Tuple[str, str]]:
        """Ask the configured model, or return None if it is unavailable."""
        from app.services.llm import get_llm_provider
        from app.services.qa_engine import QAEngine

        context = QAEngine._build_context([
            {
                "file_path": hit.file_path,
                "line_start": hit.line_start,
                "line_end": hit.line_end,
                "chunk_text": verify_citation_span(
                    sources.get(hit.file_path), hit.file_path, hit.line_start, hit.line_end,
                    max_snippet_chars=MAX_CONTEXT_CHARS,
                ).snippet,
            }
            for hit in hits
        ])
        prompt = QAEngine._build_prompt(question, context)
        result: Dict[str, Any] = {}

        def call() -> None:
            try:
                provider = get_llm_provider()
                result["answer"] = asyncio.run(provider.generate_answer(prompt))
                result["model"] = provider.model_used
            except Exception as exc:
                logger.warning("Answer generation failed: %s", exc)

        # A dedicated thread works whether or not the caller runs an event loop.
        worker = threading.Thread(target=call, daemon=True)
        worker.start()
        worker.join()
        if not result.get("answer") or result.get("model") in (None, "extractive-fallback"):
            return None
        return result["answer"], result["model"]

    @staticmethod
    def _question(row: sqlite3.Row) -> Dict[str, Any]:
        question = dict(row)
        question["question_id"] = question.pop("id")
        question["sources"] = json.loads(question["sources"])
        return question

    def list_questions(
        self, repo_id: int, limit: int = 20, offset: int = 0
    ) -> Dict[str, Any]:
        """List a repository's questions, newest first."""
        with self._connect() as db:
            total = db.execute(
                "SELECT COUNT(*) FROM questions WHERE repository_id = ?", (repo_id,)
            ).fetchone()[0]
            rows = db.execute(
                "SELECT * FROM questions WHERE repository_id = ? "
                "ORDER BY id DESC LIMIT ? OFFSET ?",
                (repo_id, limit, offset),
            ).fetchall()
        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "questions": [self._question(row) for row in rows],
        }

    def get_question(self, question_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM questions WHERE id = ?", (question_id,)
            ).fetchone()
        return self._question(row) if row else None

    def delete_question(self, question_id: int) -> Optional[Dict[str, Any]]:
        with self._write_lock, self._connect() as db:
            if not db.execute("DELETE FROM questions WHERE id = ?", (question_id,)).rowcount:
                return None
        return {"message": "Question deleted successfully", "question_id": question_id}

    # ── Statistics ───────────────────────────────────────

    def get_statistics(self, repo_id: int) -> Optional[Dict[str, Any]]:
        repo = self.get_repository(repo_id)
        if repo is None:
            return None
        with self._connect() as db:
            kinds = {
                row[0]: row[1]
                for row in db.execute(
                    "SELECT chunk_type, COUNT(*) FROM code_chunks "
                    "WHERE repository_id = ? GROUP BY chunk_type", (repo_id,)
                )
            }
            asked, average = db.execute(
                "SELECT COUNT(*), AVG(processing_time_ms) FROM questions "
                "WHERE repository_id = ?", (repo_id,)
            ).fetchone()
        return {
            "repository_id": repo_id,
            "code_statistics": {
                "total_files": repo["total_files"],
                "total_lines": repo["total_lines"],
                "total_functions": kinds.get("function", 0),
                "total_classes": kinds.get("class", 0),
                "languages": repo["languages"],
            },
            "usage_statistics": {
                "total_questions_asked": asked,
                "average_response_time_ms": average,
            },
        }


# ── Activation ───────────────────────────────────────────

@lru_cache(maxsize=8)
def _store_for(db_path: Path) -> LocalWorkspaceStore:
    return LocalWorkspaceStore(db_path)


def get_local_store() -> Optional[LocalWorkspaceStore]:
    """
    Return the shared local store, or None unless it is enabled.

    The environment is read on every call because launchers and tests set it after
    ``settings`` has been created.
    """
    enabled = os.environ.get("ENABLE_LOCAL_STORE", "").strip().lower() in ("1", "true", "yes")
    if not (enabled or settings.ENABLE_LOCAL_STORE):
        return None
    directory = (
        os.environ.get("LOCAL_WORKSPACE_DIR")
        or settings.LOCAL_WORKSPACE_DIR
        or DEFAULT_WORKSPACE_DIR
    )
    return _store_for(Path(directory).expanduser().resolve() / DATABASE_NAME)
