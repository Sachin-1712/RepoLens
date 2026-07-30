"""
RepoLens Repository Seeder Script
Populates the database with popular repositories featured in Code Wiki Managed Archives.
"""

import asyncio
import os
import sys

# Add project root to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.database import async_session
from app.models.repository import Repository
from app.models.code_chunk import CodeChunk
from app.services.embedding import EmbeddingService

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

async def seed_repositories():
    async with async_session() as session:
        print("[INFO] Seeding featured repositories into RepoLens Managed Archives...")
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
                    status="ready",
                    total_files=item["files"],
                )
                session.add(repo)
                await session.flush()
                
                # Add initial Overview CodeChunk for immediate Q&A
                sample_text = f"# {item['name']}\nArchitectural Overview for {item['name']}.\nIndexed for RepoLens Code Wiki search."
                emb = EmbeddingService.generate_embedding(sample_text)
                
                chunk = CodeChunk(
                    repository_id=repo.id,
                    file_path="README.md",
                    chunk_text=sample_text,
                    chunk_type="markdown",
                    line_start=1,
                    line_end=15,
                    language="markdown",
                    embedding=emb
                )
                session.add(chunk)
                print(f"  + Added repository: {item['name']}")
            else:
                existing.status = "ready"
                if not existing.total_files:
                    existing.total_files = item["files"]
                print(f"  [OK] Updated repository: {item['name']}")
        
        await session.commit()
        print("[DONE] Seeding completed successfully!")

if __name__ == "__main__":
    asyncio.run(seed_repositories())
