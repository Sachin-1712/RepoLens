"""
RepoLens Agent Tools – Narrowly scoped, repository-bound tools for ADK Agent.

Every tool:
- Is bound to a request-scoped repository_id (NOT exposed as an LLM argument)
- Enforces limits and input bounds
- Uses canonical resolved path safety (rejects symlinks & path traversal)
- Returns structured dictionary outputs
- Handles domain errors cleanly and logs unexpected exceptions with a trace_id
"""

import asyncio
import logging
import re
import uuid
from pathlib import Path, PureWindowsPath
from typing import Any, Dict, Iterable, List, Optional, Tuple
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.embedding import EmbeddingService
from app.services.evidence import (
    normalize_repo_path,
    slice_source_lines,
    split_source_lines,
)
from app.services.ingestion import IngestionService
from app.services.local_store import get_local_store

logger = logging.getLogger(__name__)

MAX_READ_LINES = 200
MAX_SEARCH_LIMIT = 20
MAX_RETRIEVAL_LIMIT = 10


class RepoLensToolSet:
    """
    Factory for request-scoped tools bound to a specific repository.
    Prevents LLM from manipulating repository_id or escaping repository boundary.
    """

    def __init__(
        self,
        db: AsyncSession,
        repository_id: int,
        clone_dir: Optional[str] = None,
        trace_id: Optional[str] = None,
    ):
        self.db = db
        self.repository_id = repository_id
        # Only an explicit checkout of this repository is readable. CLONE_DIR is
        # shared, so falling back to it would expose other repositories.
        self.clone_dir = clone_dir
        self.trace_id = trace_id or str(uuid.uuid4())

    def get_tools(self) -> List[Any]:
        """Return the list of tool functions bound to this repository context."""
        return [
            self.get_repository_structure,
            self.search_code,
            self.retrieve_relevant_chunks,
            self.read_file_range,
        ]

    # ── Tool 1: get_repository_structure ─────────────────

    async def get_repository_structure(self) -> Dict[str, Any]:
        """
        Get the directory and file structure of the bound repository.
        Returns a list of indexed files, line counts, and language metadata.
        """
        try:
            sql = text(
                """
                SELECT file_path, language, COUNT(*) as chunk_count, MAX(line_end) as approx_lines
                FROM code_chunks
                WHERE repository_id = :repo_id
                GROUP BY file_path, language
                ORDER BY file_path
                """
            )
            result = await self.db.execute(sql, {"repo_id": self.repository_id})
            rows = result.fetchall()

            files = []
            languages = set()
            total_lines = 0

            for r in rows:
                files.append(
                    {
                        "file_path": r.file_path,
                        "language": r.language,
                        "chunk_count": r.chunk_count,
                        "approx_lines": int(r.approx_lines or 0),
                    }
                )
                if r.language:
                    languages.add(r.language)
                total_lines += int(r.approx_lines or 0)

            return {
                "status": "success",
                "total_files": len(files),
                "total_lines": total_lines,
                "languages": sorted(list(languages)),
                "files": files,
            }
        except Exception as exc:
            logger.error(
                "Unexpected exception in get_repository_structure [trace_id=%s]: %s",
                self.trace_id,
                exc,
                exc_info=True,
            )
            return {
                "status": "error",
                "error_type": "internal_error",
                "message": f"Failed to get repository structure (trace_id={self.trace_id})",
                "trace_id": self.trace_id,
            }

    # ── Tool 2: search_code ───────────────────────────────

    async def search_code(self, query: str, limit: int = 10) -> Dict[str, Any]:
        """
        Search indexed code chunks for exact terms, symbols, or code keywords.

        Args:
            query: The search term or symbol name to look for.
            limit: Maximum number of search results to return (1 to 20).
        """
        try:
            if not query or not query.strip():
                return {
                    "status": "error",
                    "error_type": "domain_error",
                    "message": "Search query cannot be empty.",
                }

            effective_limit = max(1, min(limit, MAX_SEARCH_LIMIT))
            clean_query = f"%{query.strip()}%"

            sql = text(
                """
                SELECT id, file_path, chunk_text, chunk_type, line_start, line_end, language
                FROM code_chunks
                WHERE repository_id = :repo_id
                  AND (chunk_text ILIKE :q OR file_path ILIKE :q)
                ORDER BY id
                LIMIT :limit
                """
            )
            result = await self.db.execute(
                sql,
                {
                    "repo_id": self.repository_id,
                    "q": clean_query,
                    "limit": effective_limit,
                },
            )
            rows = result.fetchall()

            matches = [
                {
                    "file_path": r.file_path,
                    "line_start": r.line_start,
                    "line_end": r.line_end,
                    "chunk_type": r.chunk_type,
                    "language": r.language,
                    "snippet": r.chunk_text[:300],
                }
                for r in rows
            ]

            return {
                "status": "success",
                "query": query,
                "count": len(matches),
                "matches": matches,
            }
        except Exception as exc:
            logger.error(
                "Unexpected exception in search_code [trace_id=%s]: %s",
                self.trace_id,
                exc,
                exc_info=True,
            )
            return {
                "status": "error",
                "error_type": "internal_error",
                "message": f"Search failed (trace_id={self.trace_id})",
                "trace_id": self.trace_id,
            }

    # ── Tool 3: retrieve_relevant_chunks ──────────────────

    async def retrieve_relevant_chunks(
        self, query: str, limit: int = 5
    ) -> Dict[str, Any]:
        """
        Perform vector semantic similarity search over repository code chunks.

        Args:
            query: Natural language query or question about the codebase.
            limit: Maximum number of relevant chunks to retrieve (1 to 10).
        """
        try:
            if not query or not query.strip():
                return {
                    "status": "error",
                    "error_type": "domain_error",
                    "message": "Retrieval query cannot be empty.",
                }

            effective_limit = max(1, min(limit, MAX_RETRIEVAL_LIMIT))
            q_embedding = EmbeddingService.generate_embedding(query.strip())
            embedding_str = "[" + ",".join(str(x) for x in q_embedding) + "]"

            sql = text(
                """
                SELECT
                    id, file_path, chunk_text, chunk_type,
                    line_start, line_end, language,
                    1 - (embedding <=> CAST(:embedding AS vector)) AS similarity
                FROM code_chunks
                WHERE repository_id = :repo_id
                  AND embedding IS NOT NULL
                ORDER BY embedding <=> CAST(:embedding AS vector)
                LIMIT :limit
                """
            )
            result = await self.db.execute(
                sql,
                {
                    "repo_id": self.repository_id,
                    "embedding": embedding_str,
                    "limit": effective_limit,
                },
            )
            rows = result.fetchall()

            chunks = [
                {
                    "file_path": r.file_path,
                    "line_start": r.line_start,
                    "line_end": r.line_end,
                    "chunk_type": r.chunk_type,
                    "language": r.language,
                    "similarity": round(float(r.similarity), 4),
                    "snippet": r.chunk_text[:500],
                }
                for r in rows
            ]

            return {
                "status": "success",
                "query": query,
                "count": len(chunks),
                "chunks": chunks,
            }
        except Exception as exc:
            logger.error(
                "Unexpected exception in retrieve_relevant_chunks [trace_id=%s]: %s",
                self.trace_id,
                exc,
                exc_info=True,
            )
            return {
                "status": "error",
                "error_type": "internal_error",
                "message": f"Semantic retrieval failed (trace_id={self.trace_id})",
                "trace_id": self.trace_id,
            }

    # ── Tool 4: read_file_range ───────────────────────────

    async def read_file_range(
        self, file_path: str, start_line: int = 1, end_line: int = 100
    ) -> Dict[str, Any]:
        """
        Read a specific line range from a file in the repository.

        Args:
            file_path: Relative path of the file within the repository.
            start_line: 1-indexed start line (inclusive).
            end_line: 1-indexed end line (inclusive, max range of 200 lines).
        """
        try:
            # Domain input validation
            if start_line < 1:
                start_line = 1
            if end_line < start_line:
                return {
                    "status": "error",
                    "error_type": "domain_error",
                    "message": f"end_line ({end_line}) cannot be less than start_line ({start_line}).",
                }

            # Path validation (Security directive)
            parsed = PureWindowsPath(file_path.strip())  # also understands POSIX paths
            if not parsed.parts or parsed.anchor or ".." in parsed.parts:
                return {
                    "status": "error",
                    "error_type": "domain_error",
                    "message": "Invalid file path: path escapes repository root or contains path traversal.",
                }
            clean_rel_path = normalize_repo_path(file_path.strip())

            # The indexed snapshot is what citations refer to, so it comes first.
            source = await self._read_indexed_source(clean_rel_path)
            if source is None:
                source = self._read_cloned_source(clean_rel_path)
            if source is None:
                source = await self._read_chunked_source(clean_rel_path)
            if source is None:
                return {
                    "status": "error",
                    "error_type": "domain_error",
                    "message": f"File '{file_path}' not found in repository index.",
                }

            resolved_path, content, verified = source
            span = slice_source_lines(
                content, start_line, end_line, max_lines=MAX_READ_LINES
            )
            return {
                "status": "success",
                "file_path": resolved_path,
                "start_line": span["start_line"],
                "end_line": span["end_line"],
                "total_lines": span["total_lines"],
                "lines_returned": len(span["lines"]),
                "verified": verified and bool(span["lines"]),
                "content": span["content"],
            }
        except Exception as exc:
            logger.error(
                "Unexpected exception in read_file_range [trace_id=%s]: %s",
                self.trace_id,
                exc,
                exc_info=True,
            )
            return {
                "status": "error",
                "error_type": "internal_error",
                "message": f"Read file failed (trace_id={self.trace_id})",
                "trace_id": self.trace_id,
            }

    # ── Source lookup for read_file_range ────────────────
    #
    # Each returns (file path, content, verified) or None. "Verified" means the
    # content is the complete file, so its line numbers can be cited.

    async def _read_indexed_source(self, path: str) -> Optional[Tuple[str, str, bool]]:
        """Read the stored snapshot from the local store or the source_files table."""
        store = get_local_store()
        if store is not None:
            files = {
                row["file_path"]: row["content"]
                for row in await asyncio.to_thread(
                    store.get_source_files, self.repository_id
                )
            }
        else:
            result = await self.db.execute(
                text(
                    """
                    SELECT file_path, content
                    FROM source_files
                    WHERE repository_id = :repo_id
                      AND (file_path = :path OR file_path LIKE :suffix ESCAPE '!')
                    """
                ),
                self._path_parameters(path),
            )
            files = {row.file_path: row.content for row in result.fetchall()}
        match = self._match_path(path, files)
        return (match, files[match], True) if match else None

    def _read_cloned_source(self, path: str) -> Optional[Tuple[str, str, bool]]:
        """Read from a checkout, when this toolset was given one."""
        if not self.clone_dir:
            return None
        base_path = Path(self.clone_dir).resolve()
        target = base_path / path
        if not target.is_file() or not target.resolve().is_relative_to(base_path):
            return None
        content = IngestionService.read_file_safe(target)
        return None if content is None else (path, content, True)

    async def _read_chunked_source(self, path: str) -> Optional[Tuple[str, str, bool]]:
        """
        Rebuild a file from its chunks, for indexes that predate source_files.

        Chunks are placed at their recorded lines; lines no chunk covers are blank.
        """
        result = await self.db.execute(
            text(
                """
                SELECT file_path, chunk_text, line_start, line_end
                FROM code_chunks
                WHERE repository_id = :repo_id
                  AND (file_path = :path OR file_path LIKE :suffix ESCAPE '!')
                ORDER BY line_start ASC
                """
            ),
            self._path_parameters(path),
        )
        rows = result.fetchall()
        match = self._match_path(path, {row.file_path for row in rows})
        if match is None:
            return None
        lines: Dict[int, str] = {}
        for row in rows:
            if row.file_path == match:
                for number, line in enumerate(
                    split_source_lines(row.chunk_text), row.line_start or 1
                ):
                    lines.setdefault(number, line)
        content = "\n".join(
            lines.get(number, "") for number in range(1, max(lines, default=0) + 1)
        )
        return match, content, False

    def _path_parameters(self, path: str) -> Dict[str, Any]:
        escaped = re.sub(r"([!%_])", r"!\1", path)
        return {"repo_id": self.repository_id, "path": path, "suffix": f"%/{escaped}"}

    @staticmethod
    def _match_path(path: str, candidates: Iterable[str]) -> Optional[str]:
        """Accept an exact path, or a partial one that identifies a single file."""
        if path in candidates:
            return path
        matches = [item for item in candidates if item.endswith(f"/{path}")]
        return matches[0] if len(matches) == 1 else None
