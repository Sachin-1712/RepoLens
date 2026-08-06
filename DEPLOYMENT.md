# RepoLens production deployment

The recommended portfolio setup is:

- Render Docker web service for FastAPI and the frontend
- Neon PostgreSQL with pgvector for the persistent index
- Gemini Developer API for generation

The local demo database is currently about 275 MB. It fits Neon's 0.5 GB free project allowance, but monitor storage and avoid unrestricted public indexing.

## 1. Create production PostgreSQL

Create a Neon project in a region close to Render's Singapore region, then run:

```sql
CREATE EXTENSION IF NOT EXISTS vector;
```

Keep the async application connection string:

```text
DATABASE_URL=postgresql+asyncpg://USER:PASSWORD@HOST/DATABASE?ssl=require
```

RepoLens derives the synchronous psycopg2/Alembic URL automatically. An explicit
`DATABASE_URL_SYNC` remains supported for deployments that use a separate host.

Use the direct connection string for the one-time restore. The application can use a pooled hostname if Neon supplies one.

## 2. Migrate the working demo index

Create a binary-format dump inside the running local database container:

```powershell
docker exec repolens-db pg_dump -U codequery -d codequery -Fc --no-owner --no-acl -f /tmp/repolens-demo.dump
```

Restore it directly from that container. Set the production sync connection string only for the current PowerShell session:

```powershell
$repolensProdDb = "postgresql://USER:PASSWORD@HOST/DATABASE?sslmode=require"
docker exec repolens-db pg_restore --dbname $repolensProdDb --no-owner --no-acl --clean --if-exists /tmp/repolens-demo.dump
```

The restore intentionally includes the 27 repository rows, 60,000+ real code chunks, questions, vector index, and schema history. Do not commit the dump or any database URL.

Verify production data before deploying the web service:

```powershell
docker exec repolens-db psql $repolensProdDb -tAc "SELECT count(*) FROM repositories WHERE status = 'ready'; SELECT count(*) FROM code_chunks;"
```

Expected counts are 27 ready repositories and approximately 60,374 chunks.

## 3. Deploy the web service

Push the deployment branch to GitHub, create a Render Blueprint from the repository, and set the secret environment variables requested by `render.yaml`:

- `GEMINI_API_KEY`
- `DATABASE_URL`

The blueprint already sets:

- `ADK_ENABLED=true`
- `DEMO_READ_ONLY=true`
- `USE_CELERY=false`
- Gemini 3.6 Flash for Classic RAG and ADK
- a generated `SECRET_KEY`

Render starts the container, runs Alembic migrations, synchronizes the featured catalog without replacing real indexes, and launches Uvicorn.

## 4. Production verification

From an incognito browser:

1. Open `/api/v1/health` and confirm `healthy`, `database: connected`, and `adk_agent: enabled`.
2. Open `/api/v1/capabilities` and confirm `deployment.read_only: true`.
3. Open `/ui/repos.html` and confirm 27 repositories are `Synced`.
4. Ask a Classic RAG question about `karpathy/autoresearch`; confirm an answer, model label, processing time, and source cards.
5. Ask one ADK question; allow up to 30 seconds and confirm agent citations.
6. Attempt to add or delete a repository through the API and confirm HTTP 403.
7. Test the sidebar at desktop width and on a real phone.
8. Reload after the service has been idle to measure the free-host cold start before adding the URL to a resume.

## 5. Portfolio handoff

Use the screenshots in `docs/screenshots/` until production screenshots are captured. After the live URL is stable, replace them with captures from the deployed domain and add the URL to the repository About section, portfolio project card, and resume.
