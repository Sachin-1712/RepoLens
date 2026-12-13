"""Add evidence revision and source files

Revision ID: b4e7c9d12a34
Revises: ef299acd88c7
Create Date: 2026-12-13 05:00:00.000000
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "b4e7c9d12a34"
down_revision: Union[str, None] = "ef299acd88c7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("repositories", sa.Column("commit_sha", sa.String(length=64), nullable=True))
    op.add_column("repositories", sa.Column("indexed_scope", sa.JSON(), nullable=True))
    op.add_column("code_chunks", sa.Column("symbol_name", sa.Text(), nullable=True))
    op.add_column("code_chunks", sa.Column("docstring", sa.Text(), nullable=True))

    op.create_table(
        "source_files",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("repository_id", sa.Integer(), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("line_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("language", sa.String(length=50), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("repository_id", "file_path", name="uq_source_files_repository_path"),
    )


def downgrade() -> None:
    op.drop_table("source_files")
    op.drop_column("code_chunks", "docstring")
    op.drop_column("code_chunks", "symbol_name")
    op.drop_column("repositories", "indexed_scope")
    op.drop_column("repositories", "commit_sha")
