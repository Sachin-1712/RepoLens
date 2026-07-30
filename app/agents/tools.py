"""
RepoLens Agent Tools – Narrowly scoped, repository-bound tools for ADK Agent.

Every tool:
- Is bound to a request-scoped repository_id (NOT exposed as an LLM argument)
- Enforces limits and input bounds
- Uses canonical resolved path safety (rejects symlinks & path traversal)
- Returns structured dictionary outputs
- Handles domain errors cleanly and logs unexpected exceptions with a trace_id
"""

import logging
import os
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.code_chunk import CodeChunk
from app.services.embedding import EmbeddingService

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
        self.clone_dir = clone_dir or settings.CLONE_DIR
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
                SELECT file_path, language, COUNT(*) as chunk_count, SUM(line_end - line_start + 1) as approx_lines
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

            requested_range = end_line - start_line + 1
            if requested_range > MAX_READ_LINES:
                end_line = start_line + MAX_READ_LINES - 1

            # Path validation & canonical resolution (Security directive)
            clean_rel_path = file_path.strip().lstrip("/\\")

            # Immediate path traversal security check
            if ".." in clean_rel_path or os.path.isabs(file_path):
                return {
                    "status": "error",
                    "error_type": "domain_error",
                    "message": "Invalid file path: path escapes repository root or contains path traversal.",
                }

            # First, check if clone dir exists and contains the file
            content_lines = None
            if self.clone_dir and os.path.exists(self.clone_dir):
                base_path = Path(self.clone_dir).resolve()
                target_path = (base_path / clean_rel_path)

                # Canonical path security check
                try:
                    resolved_target = target_path.resolve()
                except Exception:
                    resolved_target = None

                if (
                    resolved_target is None
                    or not str(resolved_target).startswith(str(base_path))
                    or target_path.is_symlink()
                ):
                    return {
                        "status": "error",
                        "error_type": "domain_error",
                        "message": "Invalid file path: path escapes repository root or contains invalid symlinks.",
                    }

                if resolved_target.is_file():
                    try:
                        all_lines = resolved_target.read_text(
                            encoding="utf-8", errors="ignore"
                        ).splitlines()
                        content_lines = all_lines[start_line - 1 : end_line]
                    except Exception as err:
                        logger.warning("Could not read file on disk: %s", err)

            # Fallback to reconstructing lines from database code_chunks
            if content_lines is None:
                sql = text(
                    """
                    SELECT chunk_text, line_start, line_end
                    FROM code_chunks
                    WHERE repository_id = :repo_id
                      AND (file_path = :path OR file_path LIKE :rel_path)
                    ORDER BY line_start ASC
                    """
                )
                result = await self.db.execute(
                    sql,
                    {
                        "repo_id": self.repository_id,
                        "path": clean_rel_path,
                        "rel_path": f"%{clean_rel_path}",
                    },
                )
                chunks = result.fetchall()

                if not chunks:
                    return {
                        "status": "error",
                        "error_type": "domain_error",
                        "message": f"File '{file_path}' not found in repository index.",
                    }

                # Combine chunk snippets
                db_lines = []
                for c in chunks:
                    db_lines.extend(c.chunk_text.splitlines())

                content_lines = db_lines[start_line - 1 : end_line]

            content_text = "\n".join(content_lines)

            return {
                "status": "success",
                "file_path": clean_rel_path,
                "start_line": start_line,
                "end_line": start_line + len(content_lines) - 1,
                "lines_returned": len(content_lines),
                "content": content_text,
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
