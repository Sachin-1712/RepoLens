"""
Evidence primitives – exact source slicing and citation span verification.

A citation is only ever as trustworthy as the stored source it points at, so
everything here works on full file content rather than retrieved fragments.
"""

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

_NEWLINE = re.compile(r"\r\n|\r|\n")


@dataclass
class VerifiedCitation:
    """A line range checked against stored source content."""

    file_path: str
    line_start: int
    line_end: int
    commit_sha: Optional[str] = None
    symbol_name: Optional[str] = None
    verified: bool = True
    evidence_type: str = "verified_span"  # verified_span | retrieval_candidate
    relevance_score: float = 1.0
    snippet: str = ""


def split_source_lines(content: str) -> List[str]:
    """
    Split source into lines exactly as Python's parser, Git and editors count them.

    ``str.splitlines()`` also breaks on form feeds and Unicode separators, which
    shifts every following line number away from ``ast`` and GitHub.
    """
    lines = _NEWLINE.split(content)
    if lines[-1] == "":
        lines.pop()
    return lines


def normalize_repo_path(path: str) -> str:
    """Return a repository-relative path with POSIX separators."""
    path = path.replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def slice_source_lines(
    source_content: str,
    start_line: int = 1,
    end_line: Optional[int] = None,
    max_lines: int = 400,
) -> Dict[str, Any]:
    """
    Return an inclusive 1-based range of exact source lines.

    The range is clamped to the file and to ``max_lines``. A start beyond the end
    of the file yields no lines, with ``end_line == start_line - 1``.
    """
    lines = split_source_lines(source_content)
    total = len(lines)
    start = max(1, start_line)
    stop = min(total if end_line is None else end_line, total, start + max_lines - 1)
    selected = lines[start - 1:stop] if stop >= start else []
    return {
        "total_lines": total,
        "start_line": start,
        "end_line": start + len(selected) - 1,
        "lines": [
            {"line_number": number, "text": line}
            for number, line in enumerate(selected, start)
        ],
        "content": "\n".join(selected),
    }


def verify_citation_span(
    source_content: Optional[str],
    file_path: str,
    line_start: int,
    line_end: int,
    commit_sha: Optional[str] = None,
    symbol_name: Optional[str] = None,
    relevance_score: float = 1.0,
    max_snippet_chars: int = 500,
) -> VerifiedCitation:
    """
    Check that a range exists in the stored source and quote it verbatim.

    Ranges that cannot be checked (no stored source) or do not exist are returned
    unverified with an empty snippet instead of being silently adjusted.
    """
    lines = split_source_lines(source_content) if source_content else []
    verified = 1 <= line_start <= line_end <= len(lines)
    snippet = "\n".join(lines[line_start - 1:line_end]) if verified else ""
    return VerifiedCitation(
        file_path=normalize_repo_path(file_path),
        line_start=line_start,
        line_end=line_end,
        commit_sha=commit_sha,
        symbol_name=symbol_name,
        verified=verified,
        evidence_type="verified_span" if verified else "retrieval_candidate",
        relevance_score=relevance_score,
        snippet=snippet[:max(0, max_snippet_chars)],
    )
