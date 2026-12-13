"""
Code chunking service – splits source files into meaningful chunks
for embedding and retrieval.
"""

import ast
import logging
import warnings
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import List, Optional, Union

from app.services.evidence import normalize_repo_path, split_source_lines

logger = logging.getLogger(__name__)

DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def parse_python(content: str) -> Optional[ast.Module]:
    """Parse untrusted Python source, returning None when it is not valid."""
    try:
        with warnings.catch_warnings():
            # Invalid escapes in someone else's code are not our warnings.
            warnings.simplefilter("ignore")
            return ast.parse(content.removeprefix("\ufeff"))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def _signature(
    node: Union[ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef]
) -> str:
    """Render a definition header on one line, however it was wrapped."""
    if isinstance(node, ast.ClassDef):
        bases = [ast.unparse(item) for item in (*node.bases, *node.keywords)]
        return f"class {node.name}({', '.join(bases)}):" if bases else f"class {node.name}:"
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    returns = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    return f"{prefix} {node.name}({ast.unparse(node.args)}){returns}:"


@dataclass
class CodeChunkData:
    """Intermediate representation of a parsed code chunk."""

    file_path: str
    chunk_text: str
    chunk_type: str  # function | class | block
    line_start: int  # 1-indexed inclusive, decorators included
    line_end: int  # 1-indexed inclusive
    language: str
    symbol_name: Optional[str] = None  # qualified, e.g. "Session.request"
    parent_symbol: Optional[str] = None  # e.g. "Session"
    signature: Optional[str] = None
    docstring: Optional[str] = None


class ChunkingService:
    """Parses source files and extracts semantic code chunks."""

    EXTENSION_LANG_MAP = {
        ".py": "python",
        ".js": "javascript",
        ".ts": "typescript",
        ".jsx": "javascript",
        ".tsx": "typescript",
        ".java": "java",
        ".cpp": "cpp",
        ".c": "c",
        ".h": "c",
        ".hpp": "cpp",
        ".go": "go",
        ".rs": "rust",
        ".rb": "ruby",
        ".php": "php",
        ".swift": "swift",
        ".kt": "kotlin",
        ".scala": "scala",
        ".cs": "csharp",
        ".md": "markdown",
        ".txt": "text",
    }

    CHUNK_SIZE_LINES = 50  # fallback chunk size for generic splitting

    # ── Public ───────────────────────────────────────────

    @classmethod
    def detect_language(cls, file_path: str) -> str:
        """Infer a language label from a file name."""
        path = PurePosixPath(normalize_repo_path(file_path))
        language = cls.EXTENSION_LANG_MAP.get(path.suffix.lower())
        if language:
            return language
        return "markdown" if path.name.upper().startswith("README") else "unknown"

    @classmethod
    def chunk_file(
        cls,
        file_path: Path,
        repo_root: Path,
    ) -> List[CodeChunkData]:
        """
        Parse a single file and return a list of code chunks.
        Uses AST-based extraction for Python; line-based splitting otherwise.
        """
        content = cls._read(file_path)
        if content is None:
            return []

        relative = file_path.relative_to(repo_root).as_posix()
        return cls.chunk_content(relative, content, cls.detect_language(relative))

    @classmethod
    def chunk_content(
        cls, rel_path: str, content: str, language: str
    ) -> List[CodeChunkData]:
        """Chunk in-memory source. Paths are normalised to POSIX separators."""
        rel_path = normalize_repo_path(rel_path)
        if language == "python":
            return cls._extract_python_chunks(rel_path, content)
        return cls._line_chunks(rel_path, split_source_lines(content), language)

    # ── Python AST extraction ────────────────────────────

    @classmethod
    def _extract_python_chunks(
        cls, rel_path: str, content: str
    ) -> List[CodeChunkData]:
        """
        Emit one chunk per class and function (methods and nested functions
        included) plus "block" chunks for the module-level code between them.
        """
        lines = split_source_lines(content)
        tree = parse_python(content)
        if tree is None:
            logger.info("Cannot parse %s; using line-based chunks", rel_path)
            return cls._line_chunks(rel_path, lines, "python")

        chunks: List[CodeChunkData] = []
        next_gap_line = 1  # first module-level line not yet covered by a chunk

        def visit(node: ast.AST, parent: Optional[str]) -> None:
            nonlocal next_gap_line
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.expr):
                    continue  # expressions cannot contain definitions
                if not isinstance(child, DEFINITIONS):
                    visit(child, parent)
                    continue

                start = min(
                    [child.lineno] + [d.lineno for d in child.decorator_list]
                )
                end = child.end_lineno or child.lineno
                if parent is None:
                    chunks.extend(cls._line_chunks(
                        rel_path, lines, "python", next_gap_line, start - 1
                    ))
                    next_gap_line = max(next_gap_line, end + 1)
                name = f"{parent}.{child.name}" if parent else child.name
                chunks.append(CodeChunkData(
                    file_path=rel_path,
                    chunk_text="\n".join(lines[start - 1 : end]),
                    chunk_type="class" if isinstance(child, ast.ClassDef) else "function",
                    line_start=start,
                    line_end=end,
                    language="python",
                    symbol_name=name,
                    parent_symbol=parent,
                    signature=_signature(child),
                    docstring=ast.get_docstring(child),
                ))
                visit(child, name)

        try:
            visit(tree, None)
        except RecursionError:  # pathological nesting, e.g. huge elif chains
            return cls._line_chunks(rel_path, lines, "python")
        chunks.extend(
            cls._line_chunks(rel_path, lines, "python", next_gap_line, len(lines))
        )
        return chunks

    # ── Line-based extraction ────────────────────────────

    @classmethod
    def _line_chunks(
        cls,
        rel_path: str,
        lines: List[str],
        language: str,
        start: int = 1,
        end: Optional[int] = None,
    ) -> List[CodeChunkData]:
        """Split an inclusive 1-based line range into non-empty "block" chunks."""
        end = len(lines) if end is None else end
        chunks: List[CodeChunkData] = []
        for first in range(start, end + 1, cls.CHUNK_SIZE_LINES):
            last = min(first + cls.CHUNK_SIZE_LINES - 1, end)
            # Cite the code itself, not the blank lines around it.
            while first <= last and not lines[first - 1].strip():
                first += 1
            while last >= first and not lines[last - 1].strip():
                last -= 1
            if first <= last:
                chunks.append(CodeChunkData(
                    file_path=rel_path,
                    chunk_text="\n".join(lines[first - 1 : last]),
                    chunk_type="block",
                    line_start=first,
                    line_end=last,
                    language=language,
                ))
        return chunks

    # ── Helpers ──────────────────────────────────────────

    @staticmethod
    def _read(file_path: Path) -> Optional[str]:
        try:
            # PostgreSQL text columns reject NUL bytes. Some repositories
            # contain generated or malformed text files with embedded NULs.
            return file_path.read_text(
                encoding="utf-8", errors="ignore"
            ).replace("\x00", "")
        except Exception as exc:
            logger.warning("Cannot read %s: %s", file_path, exc)
            return None
