# RepoLens baseline · ec6b639

Reviewed the checkout against a separate local clone of origin/main. Scope: tracked application, frontend, migrations, tests, scripts and operational docs. Historical slide decks, PDFs, screenshots and Stitch designs are collateral, not runtime evidence. No live deployment or account was inspected.

## Working paths

- FastAPI mounts static HTML at `/ui/`, OpenAPI at `/docs`, and versioned repository, analysis, history, classic and agent endpoints. Ready-state checks and repository-scoped queries matter: an unfinished index is not an empty answer.
- Ingestion clones GitHub, filters files and chunks Python via AST or text in blocks. The analysis task replaces chunks in a database transaction, embeds locally and cleans up the checkout. Classic Q&A ranks pgvector neighbors and passes context to Gemini. ADK can search and read ranges, retry models and fall back to classic.
- Tests exercise validation, settings, ingestion filters, tool isolation, API errors and mocked orchestration. These are not end-to-end tests of cloud services.

## Findings in priority order

1. **Evidence integrity.** `qa_engine.py` presents retrieval candidates as sources, including truncated snippets. Similarity is not confidence in a claim. The agent runner combines tool output and parsed model references without proving entailment. No revision in the schema; a branch link can drift. The comparison script has no independent line labels.
2. **Offsets.** Python class and method chunks overlap, module gaps can disappear, first-line indentation can be lost and splitting on newline can add a phantom row. Concatenating chunks in the tool fallback cannot reconstruct a file reliably. Keep the original source for inspection instead.
3. **Reproducibility.** Windows, Python 3.13, fresh environment, requirements installed, no keys: `PYTHONUTF8=1 python -m pytest --cov=app -q` yielded 27 passed, 3 failed, 57% statement coverage (547 missed of 1,262). The success, retry and classic fallback tests in `test_agent.py` initialize a real GenAI client before their mocked runner. `test_qa_engine.py` includes a placeholder. No tracked CI, browser gate or accuracy floor. Several dependencies float.
4. **UX and operations.** Separate question/results pages, CDN styling and partial snippets make source checks expensive. Startup logs database initialization failures but still serves static pages; liveness does not prove readiness. Wildcard CORS, optional settings and demo mode are not tenant authentication. Do not expose arbitrary private sources.

## Deployment as configured

`render.yaml` and `DEPLOYMENT.md` describe a read-only Render Docker web service with Neon Postgres/pgvector and Celery disabled. Python 3.12 container startup runs Alembic, syncs the seed catalog and serves Uvicorn as non-root. Catalog sync alone does not index source. Compose supports local Postgres, Redis, Celery and indexing. Cloud Run/Vertex documents and PowerShell reflect a different deployment path. No production change or verification; local Docker daemon unavailable.
