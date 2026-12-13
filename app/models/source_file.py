"""
SQLAlchemy model for the `source_files` table.
Stores the exact indexed content of each file so citations can be verified
against the revision they were generated from.
"""

from sqlalchemy import (
    Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
)
from sqlalchemy.orm import relationship
from app.database import Base


class SourceFile(Base):
    __tablename__ = "source_files"

    id = Column(Integer, primary_key=True)
    # The unique constraint below doubles as the repository_id index.
    repository_id = Column(
        Integer,
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
    )

    # ── Snapshot ─────────────────────────────────────────
    file_path = Column(Text, nullable=False)  # POSIX, relative to the repo root
    content = Column(Text, nullable=False)
    sha256 = Column(String(64), nullable=False)
    line_count = Column(Integer, nullable=False, default=0)
    language = Column(String(50), nullable=True)

    # ── Timestamps ───────────────────────────────────────
    updated_at = Column(
        DateTime,
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    # ── Constraints ──────────────────────────────────────
    __table_args__ = (
        UniqueConstraint(
            "repository_id", "file_path", name="uq_source_files_repository_path"
        ),
    )

    # ── Relationships ────────────────────────────────────
    repository = relationship("Repository", back_populates="source_files")

    def __repr__(self) -> str:
        return f"<SourceFile(id={self.id}, file='{self.file_path}')>"
