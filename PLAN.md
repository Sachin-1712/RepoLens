# RepoLens Production Deployment & Hardening Plan

## Target End State
- **Deployment Platform:** Google Cloud Run (stateless container, `min-instances: 0`, auto-scaling).
- **Database / Vector Store:** Managed PostgreSQL with `pgvector` (e.g. Supabase / GCP Cloud SQL).
- **LLM Provider:** Google Gemini API (`gemini-2.5-flash` or `gemini-1.5-flash`) via official SDK, replacing local Ollama dependency.
- **Embeddings:** Lightweight CPU-friendly embedding model or hosted Google Embeddings API to keep container image minimal (< 500MB).
- **Framing & Branding:** Clean product-grade RAG engine, removing all university coursework artifacts and viva references.
- **Evaluation & Hardening:** 15–20 question benchmark across public repos with README metrics table, API key auth, rate limits, and ingestion repo size guards.

---

## Task Matrix & Timeline

### Weekend 1 — Cloud Run Deployment & Core Seam Refactoring

| Phase | Task ID | Task Description | Acceptance Criterion | Est. Hours | Files Touched | Dependencies |
|---|---|---|---|---|---|---|
| **W1.1** | **CLEAN-01** | Scrub Coursework Artifacts & Rename Branding | All PDF files (`api-docs.pdf`, `technical-report.pdf`, etc.), PRDs, slides, `.tex` files deleted. `APP_NAME` updated to `RepoLens` in code and README. `.gitignore` updated. | 1.0 | `README.md`, `app/config.py`, `app/main.py`, `.gitignore`, `[DELETE] *.pdf`, `[DELETE] *.pptx`, `[DELETE] *.tex`, `[DELETE] CodeQuery_API_PRD.md`, `[DELETE] PRD.md`, `[DELETE] Phases.md`, `[DELETE] cw_brief.txt` | None |
| **W1.2** | **LLM-01** | Replace Ollama with Hosted Gemini LLM Provider | Abstract `LLMProvider` interface created; `GeminiLLMProvider` implemented using `google-genai` / `google-generativeai`. Fallback error handled cleanly without corrupting DB state. | 2.5 | `[NEW] app/services/llm.py`, `app/services/qa_engine.py`, `app/config.py`, `app/api/questions.py`, `requirements.txt` | CLEAN-01 |
| **W1.3** | **EMB-01** | Optimize Embedding Model & Container Footprint | Replace heavy `sentence-transformers` + `torch` PyTorch stack with lightweight `fastembed` or Google Embedding API to reduce Docker image size from ~3.5GB to <400MB. | 2.0 | `app/services/embedding.py`, `requirements.txt`, `Dockerfile` | CLEAN-01 |
| **W1.4** | **DB-01** | Generate Alembic Migrations & Vector Indexing | Create explicit Alembic migration script for `repositories`, `code_chunks`, `questions`, `analysis_jobs` tables and HNSW vector index on `code_chunks.embedding`. Disable runtime `create_all`. | 2.0 | `alembic/versions/001_initial_schema.py`, `app/main.py`, `app/models/code_chunk.py` | EMB-01 |
| **W1.5** | **OPS-01** | Production Dockerfile & Cloud Run Infrastructure Setup | Multi-stage production `Dockerfile` running as non-root without `--reload`. GCP project setup, Cloud Run service deployed with secrets injected via GCP Secret Manager / Environment Variables. | 3.5 | `Dockerfile`, `docker-compose.yml`, `.env.example` | LLM-01, EMB-01, DB-01 |
| **W1.6** | **DEPLOY-01**| End-to-End Verification & Live URL Link | Ingest public repo on live Cloud Run deployment, query via live API endpoint, verify citation file/line numbers return accurately. Update README with live URL. | 1.5 | `README.md` | OPS-01 |

---

### Weekend 2 — Hardening, Quality & Benchmark Evaluation

| Phase | Task ID | Task Description | Acceptance Criterion | Est. Hours | Files Touched | Dependencies |
|---|---|---|---|---|---|---|
| **W2.1** | **AUTH-01** | Enforce API Key Authentication Middleware | Mandatory API Key middleware / FastAPI dependency enforcing `X-API-Key` header when `API_KEY` setting is configured. Unauthenticated requests return `401 Unauthorized`. | 1.5 | `[NEW] app/api/deps.py`, `app/main.py`, `app/api/repositories.py`, `app/api/questions.py`, `app/api/analysis.py` | DEPLOY-01 |
| **W2.2** | **GUARD-01**| Repo Ingestion Limits & Disk Guardrails | Enforce max repo size (e.g. 50MB / 500 files max) and repository timeout (60s) during cloning. Ensure `/tmp` clone directories are purged immediately on success or failure. | 2.0 | `app/services/ingestion.py`, `app/config.py`, `app/schemas/repository.py` | DEPLOY-01 |
| **W2.3** | **RATE-01** | Basic Rate Limiting & Error Handling | Integrate `slowapi` or custom in-memory / redis-backed rate limiter (e.g., 20 Q&A requests/min per IP/key). Return clean `429 Too Many Requests`. | 1.5 | `app/main.py`, `app/api/questions.py`, `requirements.txt` | AUTH-01 |
| **W2.4** | **TEST-01** | Fix & Expand Automated Test Suite | Mock LLM & Embedding calls in test suite; fix DB session fixtures; reach >85% test pass rate with `pytest tests/`. | 2.5 | `tests/conftest.py`, `tests/test_api.py`, `tests/test_qa_engine.py`, `tests/test_services.py` | AUTH-01, GUARD-01 |
| **W2.5** | **EVAL-01** | Create 20-Question Quality & Latency Benchmark | Automated benchmark script executing 20 questions across 3 public repos (`octocat/Hello-World`, `pallets/flask`, `fastapi/fastapi`), measuring accuracy, groundedness, latency, and cost per query. | 3.5 | `[NEW] scripts/eval_benchmark.py`, `[NEW] eval/questions.json` | TEST-01 |
| **W2.6** | **DOC-01**  | Final README & Benchmark Results Table | Professional README with Architecture Diagram, Live Demo URL, API Spec, Benchmark Results Table, and GCP Cloud Run setup instructions. | 1.5 | `README.md` | EVAL-01 |

---

### Backlog (Explicitly Deferred — Non-Goals)
- Multi-agent orchestrators (LangGraph / AutoGen / ADK).
- Kubernetes / GKE deployments.
- Full AST parsers for non-Python languages (Tree-sitter integration).
- Custom UI rewrite (retain lightweight static `/ui` vanilla frontend).
- Async Celery/Redis worker infra on Cloud Run (rely on FastAPI `BackgroundTasks` / internal async execution).

---

## Risk Table & Mitigations

| Risk | Impact | Likelihood | Mitigation Strategy |
|---|---|---|---|
| **PyTorch / Sentence-Transformers Container Bloat (>3GB)** | High (Slow Cloud Run deployment, high cold start latency ~15s+) | High | Replace PyTorch `sentence-transformers` with `fastembed` (ONNX runtime, ~150MB) or Google Gemini Embedding API (`text-embedding-004`). Reduces image size to <400MB. |
| **Cloud Run Cold Start Model Download Delay** | High (Requests time out during cold starts) | High | Pre-download model weights during Docker build step or use Google Gemini hosted embeddings API so zero model weights are loaded locally. |
| **GCP Credit Burn / Unbounded Cloud Run Costs** | High (Potential surprise GCP bill) | Low | Set Cloud Run `min-instances: 0`, `max-instances: 3`, max concurrency 80. Set GCP billing alerts at $10 / ₹1,000 threshold. |
| **Cloud Run 60-Second Ingestion Timeout** | Medium (Cloning/embedding large repos times out HTTP request) | Medium | Strict repo size limits (max 50MB, max 500 files). Ingestion executed asynchronously in background task while API returns `202 Accepted`. |
| **DB Vector Query Latency on Unindexed Tables** | Medium (Slow RAG retrieval as code chunk count grows) | High | Add explicit HNSW index (`USING hnsw (embedding vector_cosine_ops)`) in Alembic migration for `code_chunks.embedding`. |
| **503 LLM Error DB Pollution** | Low (Failed LLM calls leave corrupted Question records in DB) | High | Move DB `commit()` until after LLM call succeeds. If LLM fails, rollback session and return clean HTTP 503 error without creating orphan records. |

---

## Architectural Decision Log

1. **Decision: Replace Local Ollama with Hosted Gemini API (`gemini-2.5-flash`)**
   - *Alternative Considered:* Hosting Ollama on a GPU VM or Cloud Run container.
   - *Rationale:* Running Ollama in GCP requires an always-on GPU VM (~$50+/month) or heavy container RAM (>8GB), destroying `min-instances: 0` serverless economics. Gemini API is fast (~300ms latency), extremely cheap ($0.075 / 1M input tokens), and fits directly into GCP credit setup.

2. **Decision: Replace PyTorch Sentence-Transformers with FastEmbed or Gemini Embeddings**
   - *Alternative Considered:* Keeping `sentence-transformers` with PyTorch CPU image.
   - *Rationale:* PyTorch adds >2.5GB to the Docker image, inflating Cloud Run container download times and cold start latencies. `fastembed` uses ONNX Runtime (C++ backend, zero PyTorch dependency) with the exact same `all-MiniLM-L6-v2` model weights, bringing image size down to ~350MB.

3. **Decision: Managed PostgreSQL + pgvector (Supabase / Cloud SQL) over Embedded Vector DB**
   - *Alternative Considered:* ChromaDB or Qdrant in container.
   - *Rationale:* Stateless Cloud Run containers cannot persist vector data locally. PostgreSQL with `pgvector` allows unified relational and vector queries in a single database managed instance.

4. **Decision: FastAPI `BackgroundTasks` over Celery + Redis for Ingestion**
   - *Alternative Considered:* Maintaining Celery worker + Redis service on Cloud Run.
   - *Rationale:* Provisioning Redis and separate Celery worker containers on Cloud Run introduces unnecessary infrastructure complexity and idle cost. FastAPI's native `BackgroundTasks` runs background ingestion asynchronously within the app container.

---

## Open Questions & Assumptions

1. **GCP Database Hosting:** Will database be hosted on a free-tier Supabase PostgreSQL instance (with `pgvector` enabled out of the box) or GCP Cloud SQL PostgreSQL?
   - *Assumption:* Supabase Free Tier or GCP Cloud SQL trial tier will be used to host Postgres + `pgvector`.
2. **Embeddings Preference:** Hosted Google `text-embedding-004` (requires external API call) vs local `fastembed` ONNX `all-MiniLM-L6-v2` (runs in-process, zero API cost)?
   - *Assumption:* `fastembed` is preferred to avoid additional external embedding API latency/quota dependency while keeping Docker image minimal.
