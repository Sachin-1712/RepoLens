"""
IngestionService – handles the git clone + analysis pipeline.

The public method `queue_analysis` dispatches the heavy work to a Celery
background worker, keeping the API responsive.
"""

import logging
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import BackgroundTasks


import git  # GitPython
from sqlalchemy.orm import Session

from app.config import settings

logger = logging.getLogger(__name__)


class IngestionService:
    """Orchestrates repository cloning, parsing, and embedding."""

    # ── Public API ───────────────────────────────────────

    @staticmethod
    def queue_analysis(repo_id: int, background_tasks: Optional['BackgroundTasks'] = None) -> Optional[str]:
        """Dispatch analysis to Celery only when a worker is explicitly enabled."""
        from app.tasks.analysis import analyze_repository_task

        if settings.USE_CELERY:
            try:
                import redis

                redis.from_url(
                    settings.REDIS_URL, socket_connect_timeout=1
                ).ping()
                result = analyze_repository_task.delay(repo_id)
                logger.info(
                    "Queued analysis for repo %s -> task %s", repo_id, result.id
                )
                return result.id
            except Exception as exc:
                logger.warning(
                    "Celery dispatch failed; falling back to the API background "
                    "worker: %s",
                    exc,
                )

        if background_tasks is not None:
            background_tasks.add_task(analyze_repository_task.run, repo_id)
        else:
            analyze_repository_task.run(repo_id)
        return "local-task"

    # ── Clone logic ──────────────────────────────────────

    @staticmethod
    def clone_repository(repo_url: str, branch: str = "main") -> str:
        """
        Clone a Git repository to a temporary directory.
        Returns the path to the cloned repo.
        """
        clone_base = settings.CLONE_DIR
        os.makedirs(clone_base, exist_ok=True)

        # Create a unique directory for this clone
        clone_dir = tempfile.mkdtemp(dir=clone_base)

        logger.info("Cloning %s (branch: %s) → %s", repo_url, branch, clone_dir)

        try:
            git.Repo.clone_from(
                repo_url,
                clone_dir,
                branch=branch,
                depth=1,  # shallow clone for speed
            )
            logger.info("Clone complete: %s", clone_dir)
            return clone_dir
        except git.exc.GitCommandError as exc:
            if branch == "main":
                logger.info(
                    "Branch 'main' was unavailable; retrying with the repository default branch."
                )
                shutil.rmtree(clone_dir, ignore_errors=True)
                clone_dir = tempfile.mkdtemp(dir=clone_base)
                try:
                    git.Repo.clone_from(
                        repo_url,
                        clone_dir,
                        depth=1,
                    )
                    logger.info("Clone complete using default branch: %s", clone_dir)
                    return clone_dir
                except git.exc.GitCommandError:
                    shutil.rmtree(clone_dir, ignore_errors=True)
                    raise RuntimeError(f"Failed to clone repository: {exc}") from exc
            logger.error("Git clone failed: %s", exc)
            # Clean up on failure
            shutil.rmtree(clone_dir, ignore_errors=True)
            raise RuntimeError(f"Failed to clone repository: {exc}") from exc

    # ── Cleanup ──────────────────────────────────────────

    @staticmethod
    def cleanup(clone_dir: str) -> None:
        """Remove a cloned repo directory."""
        if clone_dir and os.path.isdir(clone_dir):
            shutil.rmtree(clone_dir, ignore_errors=True)
            logger.info("Cleaned up: %s", clone_dir)

    # ── File discovery ───────────────────────────────────

    SUPPORTED_EXTENSIONS = {
        ".py", ".js", ".ts", ".jsx", ".tsx",
        ".java", ".cpp", ".c", ".h", ".hpp",
        ".go", ".rs", ".rb", ".php", ".swift",
        ".kt", ".scala", ".cs", ".md", ".txt",
    }

    IGNORED_DIRS = {
        ".git", "node_modules", "__pycache__", "venv", ".venv",
        "dist", "build", ".next", ".tox", "env", ".eggs",
        ".cache", ".mypy_cache", ".pytest_cache",
    }

    @classmethod
    def discover_code_files(cls, repo_path: str) -> list[Path]:
        """Walk the repo and return paths of supported source files."""
        return cls.discover_with_scope(repo_path)[0]

    @classmethod
    def discover_with_scope(cls, repo_path: str) -> tuple[list[Path], int]:
        """
        Return supported source files and how many other files were left out.

        Files inside IGNORED_DIRS are dependencies or build output and are not
        counted as skipped.
        """
        code_files: list[Path] = []
        skipped_files = 0
        total_source_bytes = 0
        root = Path(repo_path)

        for dirpath, dirnames, filenames in os.walk(root):
            # Prune ignored directories in-place
            dirnames[:] = sorted(
                d for d in dirnames if d not in cls.IGNORED_DIRS
            )

            for fname in sorted(filenames):
                fpath = Path(dirpath) / fname
                if fpath.is_symlink():
                    # A link can point outside the repository.
                    skipped_files += 1
                    continue
                if fpath.suffix in cls.SUPPORTED_EXTENSIONS or fpath.name.upper().startswith("README"):
                    try:
                        file_size = fpath.stat().st_size
                    except OSError:
                        skipped_files += 1
                        continue
                    if file_size > settings.MAX_FILE_BYTES:
                        logger.info(
                            "Skipping oversized source file %s (%d bytes)",
                            fpath,
                            file_size,
                        )
                        skipped_files += 1
                        continue
                    total_source_bytes += file_size
                    if total_source_bytes > settings.MAX_TOTAL_SOURCE_BYTES:
                        raise RuntimeError(
                            "Repository exceeds the configured source-size limit "
                            f"of {settings.MAX_TOTAL_SOURCE_BYTES} bytes."
                        )
                    code_files.append(fpath)
                    if len(code_files) > settings.MAX_REPOSITORY_FILES:
                        raise RuntimeError(
                            "Repository exceeds the configured file limit "
                            f"of {settings.MAX_REPOSITORY_FILES} files."
                        )
                else:
                    skipped_files += 1

        logger.info(
            "Discovered %d code files in %s (%d skipped)",
            len(code_files),
            repo_path,
            skipped_files,
        )
        return code_files, skipped_files

    # ── Revision ─────────────────────────────────────────

    @staticmethod
    def get_head_commit_sha(repo_path: str) -> Optional[str]:
        """Return the checked-out commit, or None outside a Git repository."""
        try:
            with git.Repo(repo_path) as repository:
                return repository.head.commit.hexsha
        except (git.GitError, OSError, ValueError):
            return None

    # ── Read file content ────────────────────────────────

    @staticmethod
    def read_file_safe(file_path: Path) -> Optional[str]:
        """Read a file, returning None if binary or unreadable."""
        try:
            return file_path.read_text(
                encoding="utf-8", errors="ignore"
            ).replace("\x00", "")
        except Exception as exc:
            logger.warning("Could not read %s: %s", file_path, exc)
            return None
