"""
Incremental indexing helpers – decide what changed between two snapshots.
"""

from dataclasses import dataclass, field
from hashlib import sha256
from typing import Dict, List, Optional


@dataclass
class FileDiff:
    """Sorted file paths grouped by how they changed between snapshots."""

    added: List[str] = field(default_factory=list)
    modified: List[str] = field(default_factory=list)
    deleted: List[str] = field(default_factory=list)
    unchanged: List[str] = field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        return bool(self.added or self.modified or self.deleted)


def compute_file_sha256(content: str) -> str:
    """Hash file content as UTF-8."""
    return sha256(content.encode("utf-8")).hexdigest()


def diff_file_hashes(existing: Dict[str, str], current: Dict[str, str]) -> FileDiff:
    """Compare ``{path: sha256}`` snapshots."""
    common = existing.keys() & current.keys()
    modified = {path for path in common if current[path] != existing[path]}
    return FileDiff(
        added=sorted(current.keys() - existing.keys()),
        modified=sorted(modified),
        deleted=sorted(existing.keys() - current.keys()),
        unchanged=sorted(common - modified),
    )


def needs_reindex(
    stored_sha: Optional[str], head_sha: Optional[str], force: bool = False
) -> bool:
    """Return True unless the stored index is known to match the HEAD commit."""
    return force or not head_sha or stored_sha != head_sha
