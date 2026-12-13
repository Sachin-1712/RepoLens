# RepoLens

**Evidence-first code intelligence: inspectable module docs, import architecture, Q&A, and MCP tools backed by exact, revision-pinned file-and-line citations.**

RepoLens indexes source snapshots and AST definitions at a pinned Git commit SHA so every claim links directly to highlighted 1-based source lines without leaving the workspace or trusting an unverified snippet.

---

## The Problem

Most AI code wikis and repository RAG assistants optimize for fluent prose first and verification second:

1. **Chunking shifts reality.** Overlapping AST spans, stripped first-line indentation, and missing module-level blocks turn line references into approximations.
2. **Similarity masquerades as proof.** Naive RAG returns the top cosine-similar chunk as a "source" even when tests or docs outrank the declaring symbol.
3. **Citations drift silently.** Links without a pinned `commit_sha` break when a branch moves, and omitted directories rarely show up in generated documentation.

RepoLens makes the cost of verifying an answer near zero—and measures span localization directly in CI.

---

## Positioning vs. Code Wiki, DeepWiki, and Dosu

Source links alone are table stakes across [Code Wiki](https://codewiki.google), [DeepWiki](https://deepwiki.com), and [Dosu](https://dosu.dev). Based on public documentation and user feedback recorded in [RESEARCH.md](RESEARCH.md), each product serves a distinct workflow—and reveals clear verification gaps:

| Dimension | Code Wiki / DeepWiki / Dosu | RepoLens |
| --- | --- | --- |
| **Primary unit** | Generated wiki prose, diagrams, or PR/issue triage bots | Inspectable evidence at a pinned commit (`file:Lstart-Lend` @ `sha`) |
| **Scope transparency** | Can omit directories or regenerate without clear indexed-vs-skipped bounds | Explicit **Indexed Scope** banner (`indexed_files`, `skipped_files`, `uncommitted_files`, languages) |
| **Verification UX** | Click-through to external forge or generated summary | Zero-CDN **Evidence Studio** split-pane: click any doc symbol, import edge, or chat citation to open highlighted local source lines |
| **Retrieval accountability** | Proprietary closed evaluation | Open 60-question AST-verified benchmark enforced as a **CI regression gate** |
| **Agent interoperability** | SaaS UI / hosted Slack & GitHub integrations | Built-in dependency-free **stdio MCP server** (`python -m app.mcp_server`) for coding agents |

*Note: RepoLens does not claim a measured accuracy advantage over closed hosted tools. It publishes its own baseline-vs-evidence benchmark and makes every answer immediately inspectable.*

For background audits, competitive analysis, and architecture contracts, see [AUDIT.md](AUDIT.md), [RESEARCH.md](RESEARCH.md), and [PLAN.md](PLAN.md).

---

## Citation-Accuracy Evaluation (Measured)

RepoLens evaluates span localization offline against **60 developer questions** (20 per repository) whose ground-truth `file_path`, `line_start`, `line_end`, and `expected_snippet_anchor` are programmatically verified by Python AST on pinned upstream tags:

- `psf/requests` @ `v2.32.3` (`0e322af877`)
- `pallets/flask` @ `3.1.0` (`ab81496641`)
- `pallets/click` @ `8.1.8` (`934813e4d4`)

### Overall Comparison

| Retriever | Questions | File@1 | Span-Hit@1 | Exact-Span@1 | Mean IoU@1 | MRR | Recall@5 | Miss Rate | Citation Validity |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `BaselineChunkRetriever` | 60 | 25.0% | 8.3% | 8.3% | 0.089 | 0.137 | 25.0% | 75.0% | 100.0% |
| `EvidenceRetriever` | 60 | **81.7%** | **65.0%** | **65.0%** | **0.650** | **0.772** | **95.0%** | **5.0%** | **100.0%** |

### Per-Repository Breakdown

| Repository | Retriever | N | File@1 | Span-Hit@1 | Exact-Span@1 | Mean IoU@1 | MRR | Recall@5 | Miss Rate | Validity |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `click` | `BaselineChunkRetriever` | 20 | 15.0% | 10.0% | 10.0% | 0.116 | 0.100 | 10.0% | 90.0% | 100.0% |
| `click` | `EvidenceRetriever` | 20 | 80.0% | 65.0% | 65.0% | 0.650 | 0.754 | 90.0% | 10.0% | 100.0% |
| `flask` | `BaselineChunkRetriever` | 20 | 35.0% | 10.0% | 10.0% | 0.100 | 0.178 | 35.0% | 65.0% | 100.0% |
| `flask` | `EvidenceRetriever` | 20 | 80.0% | 70.0% | 70.0% | 0.700 | 0.812 | 100.0% | 0.0% | 100.0% |
| `requests` | `BaselineChunkRetriever` | 20 | 25.0% | 5.0% | 5.0% | 0.050 | 0.133 | 30.0% | 70.0% | 100.0% |
| `requests` | `EvidenceRetriever` | 20 | 85.0% | 60.0% | 60.0% | 0.600 | 0.750 | 95.0% | 5.0% | 100.0% |

- **File@1**: Top-1 result points to the exact declaring file.
- **Span-Hit@1**: Top-1 result matches the declaring file and line span (Line IoU >= 0.5, >= 80% ground-truth coverage within 3x length, or clean >= 5-line sub-span).
- **Exact-Span@1**: Top-1 start and end lines within +/- 2 lines of the AST definition.
- **Citation Validity**: Fraction of top-5 emitted spans pointing to existing files with in-bounds 1-based line ranges.
- **CI Regression Gate**: [`.github/workflows/ci.yml`](.github/workflows/ci.yml) verifies the dataset and fails the build if `File@1 < 0.70`, `Span-Hit@1 < 0.60`, or `Validity < 0.99`. Full failure cases are logged in [`eval/RESULTS.md`](eval/RESULTS.md).

Reproduce locally:

```bash
python -m eval.verify_dataset --repos-dir .cache --clone-missing
python -m eval.run_eval --repos-dir .cache --clone-missing --mode both --output eval/results.json --markdown eval/RESULTS.md --min-file-at-1 0.70 --min-span-at-1 0.60 --min-validity 0.99
```

---

## Core Capabilities

- **Zero-CDN Evidence Studio UI (`frontend/`)**: Accessible dark/light split-pane interface with zero external CDN dependencies:
  - **File & Symbol Explorer**: Directory tree with `/` filter and direct line jump.
  - **Docs Tab**: Indexed scope banner (`commit_sha`, indexed/skipped/uncommitted counts, language distribution) and module/class/function cards with clickable `Lstart-Lend` citations.
  - **Architecture Tab**: Interactive SVG module dependency graph derived from real AST import statements, group filters, zoom controls, and an import edges table that opens the exact `import` line.
  - **Ask Tab**: Grounded Q&A with clickable inline citations, `Verified span` vs `Retrieval candidate` evidence badges, copyable `file:Lstart-Lend @ sha` citations, question history, and optional ADK agent mode.
  - **Source Inspector**: 1-based numbered source lines with highlighted ranges, revision-drift warning, symbol quick-jump, and chunked full-file loading.
- **Evidence & Hybrid Retrieval Engine (`app/services/`)**:
  - `ChunkingService`: Preserves exact leading indentation, decorator-inclusive AST spans, module-level gap blocks, and POSIX paths.
  - `EvidenceRetriever`: Code-aware tokenizer (splitting camelCase, PascalCase, snake_case, and dotted names), weighted multi-field BM25 (`symbol_name` + `signature`, `file_path`, `docstring`, body), specificity ranking, path hygiene, optional pgvector Reciprocal Rank Fusion, and `verify_citation_span`.
  - `reindexer`: SHA-256 + commit-SHA incremental file diffing (`POST /api/v1/repositories/{id}/sync`).
- **Stdio MCP Server (`app/mcp_server.py`)**: Dependency-free JSON-RPC 2.0 MCP server (`2024-11-05`) supporting newline and `Content-Length` framing with 6 tools (`list_repositories`, `search_code`, `ask_codebase`, `read_verified_lines`, `get_module_docs`, `get_architecture`).

---

## Quickstart

### Option 1: Zero-Docker Local Workspace (Recommended for Local Exploration)

Requires Python 3.12+ and Git (no Docker, Postgres, or Gemini key required; optional `GEMINI_API_KEY` enables LLM prose synthesis on top of verified spans):

```bash
git clone https://github.com/Sachin-1712/RepoLens.git
cd RepoLens
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Index the current repository (or pass --repo /path/to/repo) and start Evidence Studio
python scripts/run_local_demo.py --repo . --port 8000
```

Open `http://127.0.0.1:8000/ui/` (API docs at `http://127.0.0.1:8000/docs`).

### Option 2: Connect a Coding Agent via MCP

Index a workspace (`python scripts/run_local_demo.py --workspace .cache/workspace --repo /path/to/repo --index-only`), then add to your MCP client configuration:

```json
{
  "mcpServers": {
    "repolens": {
      "command": "python",
      "args": ["-m", "app.mcp_server", "--workspace", ".cache/workspace"]
    }
  }
}
```

### Option 3: Docker Compose (PostgreSQL + pgvector + Celery)

```bash
cp .env.example .env
# Optionally set GEMINI_API_KEY in .env
docker compose up --build -d
```

---

## API Surface

All endpoints live under `/api/v1`:

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Runtime and database/SQLite status |
| `GET` | `/capabilities` | Feature flags (`classic_rag`, `adk_agent`, `workspace`, `storage_mode`, `read_only`) |
| `GET` / `POST` | `/repositories` | List repositories or clone & index a GitHub repo |
| `GET` / `PUT` / `DELETE` | `/repositories/{id}` | Inspect, re-analyze, or delete a repository |
| `GET` | `/repositories/{id}/docs` | Revision-pinned module/symbol docs and indexed scope |
| `GET` | `/repositories/{id}/architecture` | AST import dependency graph (nodes & line-cited edges) |
| `GET` | `/repositories/{id}/files` | Indexed file list with SHA-256 hashes and symbol counts |
| `GET` | `/repositories/{id}/files/content` | Exact 1-based line slice (`path`, `start_line`, `end_line`) |
| `POST` | `/repositories/{id}/sync` | Incremental SHA-256 / commit-SHA sync |
| `POST` / `GET` | `/repositories/{id}/questions` | Evidence-backed Q&A and saved question history |
| `POST` | `/repositories/{id}/agent/questions` | Bounded Google ADK agent investigation |

---

## Verification

```bash
python -m pytest -q
python -m compileall -q app scripts eval
node --check frontend/app.js
python -m eval.verify_dataset --repos-dir .cache --clone-missing
python -m eval.run_eval --repos-dir .cache --clone-missing --mode both --min-file-at-1 0.70 --min-span-at-1 0.60 --min-validity 0.99
```

---

## Honest Limitations

- **Span localization vs. answer entailment**: The 60-question benchmark measures whether RepoLens locates the right declaring file and line range (`65.0%` Span-Hit@1, `95.0%` Recall@5). When a generative model summarizes retrieved code, RepoLens does not formally prove prose entailment—it surfaces exact verified spans so a reviewer can check the code directly, and reports retrieval score as match relevance rather than answer probability.
- **Language depth**: AST symbol extraction, docstrings, and import dependency graphs are deep for Python; JavaScript/TypeScript imports use regex matching, and other supported extensions use line-block chunking.
- **Database verification scope**: The Alembic migration (`b4e7c9d12a34`) adding `commit_sha`, `indexed_scope`, `symbol_name`, `docstring`, and `source_files` was verified via PostgreSQL offline SQL DDL generation (`alembic upgrade head --sql`) and SQLite integration tests; a live PostgreSQL/pgvector server was not started in this verification environment.
- **Local workspace default**: The zero-Docker SQLite workspace runs offline lexical+AST retrieval by default (dense embeddings optional).
- **Public deployment hardening**: Public deployments should keep `DEMO_READ_ONLY=true` or add authentication and rate limiting before enabling untrusted repository indexing.
