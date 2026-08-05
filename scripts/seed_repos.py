"""
RepoLens Repository Seeder Script
Populates the database with popular repositories featured in Code Wiki Managed Archives.
"""

import asyncio
import argparse
import os
import sys

# Add project root to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from sqlalchemy import delete, func, select

from app.database import async_session
from app.models.repository import Repository
from app.models.code_chunk import CodeChunk

FEATURED_REPOSITORIES = [
    {"name": "charmbracelet/crush", "url": "https://github.com/charmbracelet/crush", "branch": "main", "files": 42},
    {"name": "mcp-use/mcp-use", "url": "https://github.com/mcp-use/mcp-use", "branch": "main", "files": 28},
    {"name": "adrianhajdin/threejs-portfolio", "url": "https://github.com/adrianhajdin/threejs-portfolio", "branch": "main", "files": 35},
    {"name": "jack-1-max/next-portfolio-template", "url": "https://github.com/jack-1-max/next-portfolio-template", "branch": "main", "files": 19},
    {"name": "adrianhajdin/award-winning-website", "url": "https://github.com/adrianhajdin/award-winning-website", "branch": "main", "files": 51},
    {"name": "ossu/computer-science", "url": "https://github.com/ossu/computer-science", "branch": "main", "files": 12},
    {"name": "IAmTomShaw/f1-race-replay", "url": "https://github.com/IAmTomShaw/f1-race-replay", "branch": "main", "files": 24},
    {"name": "rposhala/Recommender-System-on-MovieLens-dataset", "url": "https://github.com/rposhala/Recommender-System-on-MovieLens-dataset", "branch": "main", "files": 15},
    {"name": "obra/superpowers", "url": "https://github.com/obra/superpowers", "branch": "main", "files": 68},
    {"name": "Ask-for-referral/linkedIn-job-directory", "url": "https://github.com/Ask-for-referral/linkedIn-job-directory", "branch": "main", "files": 30},
    {"name": "Ali-Sanati/Portfolio", "url": "https://github.com/Ali-Sanati/Portfolio", "branch": "main", "files": 22},
    {"name": "serenakeyitan/awesome-notebookLM-prompts", "url": "https://github.com/serenakeyitan/awesome-notebookLM-prompts", "branch": "main", "files": 14},
    {"name": "affaan-m/everything-claude-code", "url": "https://github.com/affaan-m/everything-claude-code", "branch": "main", "files": 85},
    {"name": "google-labs-code/stitch-skills", "url": "https://github.com/google-labs-code/stitch-skills", "branch": "main", "files": 46},
    {"name": "karpathy/autoresearch", "url": "https://github.com/karpathy/autoresearch", "branch": "main", "files": 9},
    {"name": "chenglou/pretext", "url": "https://github.com/chenglou/pretext", "branch": "main", "files": 18},
    {"name": "ultraworkers/claw-code", "url": "https://github.com/ultraworkers/claw-code", "branch": "main", "files": 73},
    {"name": "confident-ai/deepeval", "url": "https://github.com/confident-ai/deepeval", "branch": "main", "files": 120},
    {"name": "santifer/career-ops", "url": "https://github.com/santifer/career-ops", "branch": "main", "files": 33},
    {"name": "JuliusBrussee/caveman", "url": "https://github.com/JuliusBrussee/caveman", "branch": "main", "files": 16},
    {"name": "mattpocock/skills", "url": "https://github.com/mattpocock/skills", "branch": "main", "files": 27},
    {"name": "vercel-labs/opensrc", "url": "https://github.com/vercel-labs/opensrc", "branch": "main", "files": 64},
    {"name": "langflow-ai/openrag", "url": "https://github.com/langflow-ai/openrag", "branch": "main", "files": 105},
]

async def seed_repository_catalog(force_reindex: bool = False) -> list[int]:
    """Create truthful catalog records and remove legacy fabricated chunks."""
    index_ids: list[int] = []
    async with async_session() as session:
        print("[INFO] Syncing the RepoLens featured repository catalog...")
        for item in FEATURED_REPOSITORIES:
            res = await session.execute(
                select(Repository).where(Repository.repo_url == item["url"])
            )
            existing = res.scalar_one_or_none()
            if not existing:
                repo = Repository(
                    name=item["name"],
                    repo_url=item["url"],
                    branch=item["branch"],
                    status="pending",
                    total_files=0,
                )
                session.add(repo)
                await session.flush()
                index_ids.append(repo.id)
                print(f"  + Added catalog entry: {item['name']} [pending]")
            else:
                chunk_count = (
                    await session.execute(
                        select(func.count())
                        .select_from(CodeChunk)
                        .where(CodeChunk.repository_id == existing.id)
                    )
                ).scalar() or 0
                legacy_placeholder = (
                    await session.execute(
                        select(CodeChunk.id).where(
                            CodeChunk.repository_id == existing.id,
                            CodeChunk.chunk_text.like(
                                "%Indexed for RepoLens Code Wiki search.%"
                            ),
                        )
                    )
                ).scalar_one_or_none()

                if legacy_placeholder is not None and chunk_count <= 1:
                    await session.execute(
                        delete(CodeChunk).where(
                            CodeChunk.repository_id == existing.id
                        )
                    )
                    chunk_count = 0

                if force_reindex or chunk_count == 0:
                    existing.status = "pending"
                    existing.total_files = 0
                    existing.total_lines = 0
                    index_ids.append(existing.id)

                print(
                    f"  [OK] {item['name']}: "
                    f"{'queued for real indexing' if existing.id in index_ids else 'real index retained'}"
                )
        
        await session.commit()
        print("[DONE] Catalog sync completed.")
    return index_ids


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sync RepoLens featured repositories and optionally index their real source."
    )
    parser.add_argument(
        "--index",
        action="store_true",
        help="Clone, chunk, and embed repositories that do not yet have a real index.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-index repositories even when a real index already exists.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Index at most N catalog repositories during this run.",
    )
    return parser.parse_args()

if __name__ == "__main__":
    args = parse_args()
    repository_ids = asyncio.run(seed_repository_catalog(force_reindex=args.force))
    if args.index:
        from app.tasks.analysis import analyze_repository_task

        selected_ids = repository_ids[: args.limit] if args.limit else repository_ids
        failures: list[tuple[int, str]] = []
        for position, repository_id in enumerate(selected_ids, 1):
            print(
                f"[INDEX {position}/{len(selected_ids)}] "
                f"Analyzing repository #{repository_id}..."
            )
            try:
                analyze_repository_task.run(repository_id)
            except Exception as exc:
                failures.append((repository_id, str(exc)))
                print(f"[FAILED] Repository #{repository_id}: {exc}")

        completed = len(selected_ids) - len(failures)
        print(
            f"[DONE] Indexed {completed}/{len(selected_ids)} repositories "
            f"({len(failures)} failed)."
        )
        if failures:
            print("[FAILED IDS] " + ", ".join(str(repo_id) for repo_id, _ in failures))
    elif repository_ids:
        print(
            f"[NEXT] {len(repository_ids)} repositories need real indexing. "
            "Run this script again with --index."
        )
