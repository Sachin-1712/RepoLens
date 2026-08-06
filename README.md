# RepoLens

RepoLens is a source-grounded code intelligence application. It clones GitHub repositories, builds a semantic pgvector index, and answers natural-language questions with file and line citations.

![RepoLens search interface](docs/screenshots/repolens-home.png)

## What works

- Classic RAG over real repository source with semantic retrieval and cited snippets
- Gemini 3.6 Flash generation with a fast Flash-Lite fallback
- An extractive RAG fallback when the model API is unavailable or rate-limited
- Experimental Google ADK agent mode with repository-bound investigation tools
- 27 demo repositories indexed locally into 60,000+ real code chunks
- Repository add, index, re-index, delete, status, statistics, and question history flows
- Responsive dark editorial UI with a persistent desktop sidebar and mobile drawer
- FastAPI health, capability, and OpenAPI endpoints

![Grounded answer with source evidence](docs/screenshots/repolens-grounded-answer.png)

## How it works

```text
Browser
  -> FastAPI API
     -> PostgreSQL + pgvector semantic retrieval
     -> Gemini generation or extractive fallback
     -> Answer + file/line evidence

Experimental ADK mode
  -> Google ADK agent
     -> repository structure / semantic search / exact search / file-range tools
     -> bounded investigation + citations
```

The indexed repository is fixed by the API route and is never chosen by the model. Agent tools are read-only, validate paths, and cannot execute repository code.

## Run locally

Requirements: Docker Desktop, Docker Compose, Git, and a Gemini API key from Google AI Studio.

```bash
git clone https://github.com/Sachin-1712/RepoLens.git
cd RepoLens
cp .env.example .env
```

Set `GEMINI_API_KEY` in `.env`, then start the application:

```bash
docker compose up --build -d
```

Open `http://localhost:8000`. API documentation is at `http://localhost:8000/docs`.

### Load the featured repositories

The container startup synchronizes the featured catalog without fabricating source data. To clone and build the real index for catalog entries that are not ready:

```bash
docker compose exec api python scripts/seed_repos.py --index
```

Indexing all featured repositories is CPU-, network-, and storage-intensive. Use `--limit 3` for a smaller local demo. Existing real indexes are retained unless `--force` is supplied.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | empty | Google AI Studio Gemini API key |
| `LLM_MODEL` | `gemini-3.6-flash` | Classic RAG generation model |
| `GEMINI_MODEL` | `gemini-3.6-flash` | ADK agent model |
| `ADK_FALLBACK_MODEL` | `gemini-3.5-flash-lite` | ADK fallback when the preferred model is unavailable |
| `LLM_REQUEST_TIMEOUT_SECONDS` | `12` | Per-model timeout before failover |
| `ADK_ENABLED` | `true` | Exposes the experimental agent mode |
| `DEMO_READ_ONLY` | `false` | Disable repository add, re-index, and delete operations |
| `USE_VERTEX_AI` | `false` | Use Vertex AI instead of an API key |
| `DATABASE_URL` | local Compose database | Async PostgreSQL connection |
| `DATABASE_URL_SYNC` | derived from `DATABASE_URL` in production | Optional sync PostgreSQL connection for workers/migrations |
| `USE_CELERY` | `false` | Use Redis/Celery instead of in-process background indexing |

Classic RAG remains usable without a cloud model: it returns a clearly labeled extractive answer from retrieved source evidence.

## API

All application endpoints use the `/api/v1` prefix.

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/health` | Database and runtime health |
| `GET` | `/capabilities` | RAG and ADK availability |
| `GET` | `/repositories` | List repositories |
| `POST` | `/repositories` | Add and index a GitHub repository |
| `PUT` | `/repositories/{id}` | Rename or re-index a repository |
| `DELETE` | `/repositories/{id}` | Delete repository data |
| `POST` | `/repositories/{id}/questions` | Ask with Classic RAG |
| `POST` | `/repositories/{id}/agent/questions` | Ask with the ADK agent |
| `GET` | `/repositories/{id}/questions` | Question history |
| `GET` | `/questions/{id}` | Retrieve a saved answer |
| `GET` | `/repositories/{id}/analysis` | Indexing job status |
| `GET` | `/repositories/{id}/statistics` | Repository statistics |

## Verify

```bash
pytest -q
python -m compileall app scripts
node --check frontend/app.js
```

The browser flow should be verified from repository selection through answer generation and rendered source evidence.

## Deployment

`render.yaml` defines the Docker web service. A production deployment also needs:

1. A persistent PostgreSQL database with the `vector` extension.
2. `DATABASE_URL` configured for that database (`DATABASE_URL_SYNC` is optional and derived automatically).
3. A Gemini API key or Vertex AI configuration.
4. The local indexed data migrated to production, or the featured catalog indexed after deployment.

The Render blueprint enables `DEMO_READ_ONLY=true` so public visitors can ask questions without modifying the curated index.

Do not rely on container storage for the vector index. Repository clones are temporary; PostgreSQL is the source of truth for indexed chunks and saved answers.

## Current limitations

- ADK mode is slower and uses multiple model calls; Classic RAG is the public default.
- Free model quotas and temporary provider demand can trigger the extractive fallback.
- The included frontend uses the Tailwind CDN. A future build pipeline can compile and self-host Tailwind assets.
- Public deployments should add abuse controls before allowing unrestricted indexing of arbitrary repositories.
