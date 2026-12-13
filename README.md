# RepoLens

**Living Code Wiki & Evidence Atlas: inspectable architecture wikis, interactive call/class diagrams, semantic PR diffs, local CLI, MCP server, and streaming Gemini Q&A backed by exact, revision-pinned file-and-line citations.**

![RepoLens Living Code Wiki & Evidence Atlas Demo](docs/screenshots/repolens-demo.gif)

RepoLens indexes source snapshots and Python AST symbol definitions at a pinned Git commit SHA so every architectural claim, wiki walkthrough, and Copilot answer links directly to syntax-highlighted 1-based source lines without leaving the workspace or trusting an unverified snippet.

---

## The Problem

Most AI code wikis and repository RAG assistants optimize for fluent prose first and verification second:

1. **Chunking shifts reality.** Overlapping AST spans, stripped first-line indentation, and missing module-level blocks turn line references into approximations.
2. **Similarity masquerades as proof.** Naive RAG returns the top cosine-similar chunk as a "source" even when tests or docs outrank the declaring symbol.
3. **Citations drift silently.** Links without a pinned `commit_sha` break when a branch moves, omitted directories stay invisible, and proprietary cloud wikis leave private local repos and PR diffs unserved.

RepoLens makes verifying an answer effortless—and enforces span localization directly in CI.

---

## Positioning vs. Code Wiki, DeepWiki, and Dosu

Source links alone are table stakes across [Code Wiki](https://codewiki.google), [DeepWiki](https://deepwiki.com), and [Dosu](https://dosu.dev). Based on public documentation and user feedback recorded in [`RESEARCH.md`](RESEARCH.md), RepoLens pairs the strongest living-wiki workflows with an obsidian editorial evidence studio and ships the local/PR capabilities hosted tools leave out:

| Dimension | Code Wiki / DeepWiki / Dosu | RepoLens |
| --- | --- | --- |
| **Living Wiki & Diagrams** | Hosted prose wikis and cloud-generated diagrams | Hierarchical subsystem wiki pages + interactive **`@xyflow/react`** module graph, **Mermaid Class Hierarchy**, and **Sequence Call Trace** linked to exact lines |
| **Verification UX** | Click-through to external forge or generated summary | Split-pane **Obsidian Editorial / Swiss Paper** UI (`web/`): inline citations, hoverable `Verified span` badges, and slide-over syntax-highlighted **Code Drawer** pinned to `commit_sha` |
| **Local & Private Repos** | Hosted SaaS tied to GitHub/GitLab visibility ("CLI coming soon" on Code Wiki) | First-class **`repolens` CLI** (`index`, `ask`, `diff`, `export`, `serve`, `mcp`, `eval`) over local SQLite (`LocalWorkspaceStore`) — zero Docker or Postgres required |
| **PR & Commit Intelligence** | Hosted PR/issue triage bots (`Dosu`) or static docs | **Semantic AST PR/Commit Diff** comparing symbols, signatures, import edges, and affected wiki pages, with copyable PR Markdown |
| **Retrieval Accountability** | Proprietary closed evaluation | Open **60-question AST-verified benchmark** enforced in CI + live **Eval Trust Dashboard** comparing baseline vs. hybrid retrieval |
| **Agent Interoperability** | Hosted UI / Slack / GitHub integrations | Built-in dependency-free **stdio MCP server** (`repolens mcp` / `python -m app.mcp_server`) for coding agents |

*Note: RepoLens does not claim a measured accuracy advantage over closed hosted tools. It publishes its own baseline-vs-evidence benchmark and makes every answer immediately inspectable.*

For background audits, competitive analysis, and architecture contracts, see [`AUDIT.md`](AUDIT.md), [`RESEARCH.md`](RESEARCH.md), and [`PLAN.md`](PLAN.md).

---

## Product Tour

| View | What It Shows |
| --- | --- |
| **Living Wiki & Code Drawer** | [![Wiki and Code Drawer](docs/screenshots/repolens-v2-wiki-code.png)](docs/screenshots/repolens-v2-wiki-code.png) |
| **Diagrams Studio (`@xyflow/react` + Mermaid)** | [![Diagrams Studio](docs/screenshots/repolens-v2-diagrams.png)](docs/screenshots/repolens-v2-diagrams.png) |
| **Streaming Gemini Copilot & Verified Spans** | [![Streaming Copilot](docs/screenshots/repolens-v2-copilot.png)](docs/screenshots/repolens-v2-copilot.png) |
| **Semantic AST PR Wiki Diff** | [![PR Wiki Diff](docs/screenshots/repolens-v2-diff.png)](docs/screenshots/repolens-v2-diff.png) |
| **Citation Accuracy Eval Dashboard** | [![Eval Dashboard](docs/screenshots/repolens-v2-eval.png)](docs/screenshots/repolens-v2-eval.png) |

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
- **CI Regression Gate**: [`.github/workflows/ci.yml`](.github/workflows/ci.yml) builds `web/`, runs all unit & integration tests, verifies the dataset, and fails the build if `File@1 < 0.70`, `Span-Hit@1 < 0.60`, or `Validity < 0.99`. Full failure cases are logged in [`eval/RESULTS.md`](eval/RESULTS.md).

Reproduce locally:

```bash
python -m eval.verify_dataset --repos-dir .cache --clone-missing
python -m eval.run_eval --repos-dir .cache --clone-missing --mode both --output eval/results.json --markdown eval/RESULTS.md --min-file-at-1 0.70 --min-span-at-1 0.60 --min-validity 0.99
```

---

## Core Capabilities

- **Living Code Wiki & Evidence Atlas (`web/`)**: React 19 + TypeScript + Tailwind CSS v4 + `@xyflow/react` + Dagre + Mermaid 11 + `highlight.js` web app (`Obsidian Editorial` dark & `Swiss Paper` light themes):
  - **Wiki Overview & Subsystem Pages**: Indexed scope telemetry (`commit_sha`, indexed/skipped/uncommitted counts, language breakdown), subsystem cards, module walkthroughs with clickable `Lstart-Lend` citations, and caller/callee traceability.
  - **Diagrams Studio**: Interactive `@xyflow/react` + Dagre dependency graph (amber upstream / emerald downstream highlight, edge import-line drawer jump), Mermaid **Class Hierarchy** (inheritance & composition + searchable method index), and Mermaid **Sequence Trace** (multi-hop AST call graph + execution stack).
  - **PR Wiki Diff**: AST symbol delta (`added`, `modified`, `removed`), signature changes, import edge changes, affected wiki pages, and one-click copyable PR Markdown summary across any commit pair or `WORKING` tree.
  - **Contextual Streaming Copilot**: Server-Sent Events (`POST /chat/stream`) grounded on the open file/symbol/wiki page with live Gemini streaming (or structured local evidence synthesis when offline) and `Verified span` vs `Retrieval candidate` cards.
  - **Code Drawer & `Cmd+K` / `Ctrl+K` Command Palette**: Instant global search across pages, symbols, files, and snippets; slide-over source inspection with `highlight.js` syntax highlighting, revision-drift warnings, symbol quick-jump, and chunked full-file paging.
  - **Eval Dashboard**: Live interactive explorer over `eval/results.json` with threshold pills and cross-repository failure span inspection.
- **Evidence & Hybrid Retrieval Engine (`app/services/`)**:
  - `ChunkingService`: Preserves exact leading indentation, decorator-inclusive AST spans, module-level gap blocks, and POSIX paths.
  - `EvidenceRetriever`: Code-aware tokenizer (splitting camelCase, PascalCase, snake_case, and dotted names), weighted multi-field BM25 (`symbol_name` + `signature`, `file_path`, `docstring`, body), specificity ranking, path hygiene, optional pgvector Reciprocal Rank Fusion, and `verify_citation_span`.
  - `wiki.py`, `diagrams.py`, `git_diff.py`, `reindexer.py`: AST symbol/call/class indexers, Mermaid generators, git semantic diff, and SHA-256 + commit-SHA incremental sync.
- **Local & Private `repolens` CLI (`app/cli.py`)**: Index directories locally, launch the web studio, run semantic diffs in CI/terminals, export static Markdown/Mermaid wikis, start MCP, or run the eval benchmark.
- **Stdio MCP Server (`app/mcp_server.py`)**: Dependency-free JSON-RPC 2.0 MCP server (`2024-11-05`) supporting newline and `Content-Length` framing with 6 tools (`list_repositories`, `search_code`, `ask_codebase`, `read_verified_lines`, `get_module_docs`, `get_architecture`).

---

## Quickstart

### Option 1: Zero-Docker Local Workspace & CLI (Recommended)

Requires Python 3.12+ (or 3.13) and Git (Node 20+ or Bun needed only to build the React `web/` bundle from source). No Docker or Postgres required:

```bash
git clone https://github.com/Sachin-1712/RepoLens.git
cd RepoLens
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e .

# Build the React frontend bundle (served cleanly by FastAPI at /ui/)
cd web && npm install && npm run build && cd ..

# Index the current repository and start RepoLens Studio on port 8088
repolens serve --repo . --port 8088
```

Or without building `web/`, FastAPI automatically falls back to the zero-dependency `frontend/` client at `http://127.0.0.1:8088/ui/` (API docs at `http://127.0.0.1:8088/docs`).

> **Privacy Note (`repolens ask` & Copilot)**: When no `GEMINI_API_KEY` or GCP Vertex AI project is configured, `index`, `list`, `diff`, `export`, `mcp`, `eval`, and `ask` run 100% locally on your machine with zero network calls. When a Gemini key or GCP project is configured (including via `.env`), `repolens ask` and the streaming Copilot send the retrieved cited code excerpts and question to Gemini for answer synthesis.

### Common `repolens` CLI Commands

```bash
repolens index /path/to/repo --name my-service      # Index a local repo (add --embeddings for local dense vectors)
repolens list                                       # List locally indexed repositories
repolens ask my-service "How is auth validated?"    # Answer with verified file:line citations (--json supported)
repolens diff /path/to/repo --markdown              # Generate semantic AST + import PR summary markdown
repolens export my-service --out ./docs/wiki        # Export OVERVIEW.md, pages/*.md, and diagrams/*.mmd
repolens mcp                                        # Run stdio JSON-RPC 2.0 MCP server for coding agents
repolens eval --repos-dir .cache --clone-missing    # Run the 60-question citation-accuracy benchmark
```

### Option 2: Connect a Coding Agent via MCP

```bash
repolens index /path/to/repo --workspace .cache/workspace
```

Add to your MCP client configuration:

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

### Option 3: Docker Compose / Multi-Stage Image (PostgreSQL + pgvector)

```bash
cp .env.example .env
# Optionally set GEMINI_API_KEY in .env
docker compose up --build -d
```

The multi-stage [`Dockerfile`](Dockerfile) compiles `web/dist` with Node 20 and bundles it into the Python runtime image.

---

## API Surface

All endpoints live under `/api/v1`:

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Runtime and database/SQLite status |
| `GET` | `/capabilities` | Feature flags (`classic_rag`, `adk_agent`, `workspace`, `storage_mode`, `read_only`) |
| `GET` / `POST` | `/repositories` | List repositories or clone & index a GitHub repo |
| `GET` / `PUT` / `DELETE` | `/repositories/{id}` | Inspect, re-analyze, or delete a repository |
| `GET` | `/repositories/{id}/wiki` | Living Wiki overview, subsystems, entry points, and architecture Mermaid |
| `GET` | `/repositories/{id}/wiki/pages/{slug}` | Synthesised subsystem/module page, walkthrough, and verified citations |
| `GET` | `/repositories/{id}/diagrams/class` | AST class hierarchy diagram + searchable class/method metadata |
| `GET` | `/repositories/{id}/diagrams/sequence` | Multi-hop AST call sequence diagram & step-by-step trace |
| `GET` | `/repositories/{id}/commits` | Recent Git commits + dirty working-tree flag (local workspaces) |
| `GET` | `/repositories/{id}/diff` | Semantic AST symbol + import-edge diff and PR Markdown between any two refs |
| `GET` | `/repositories/{id}/search` | Unified global search across wiki pages, symbols, files, and code |
| `POST` | `/repositories/{id}/chat/stream` | SSE streaming grounded answer (`status`, `citations`, `token`, `done`) |
| `GET` | `/repositories/{id}/docs` | Revision-pinned module/symbol docs and indexed scope |
| `GET` | `/repositories/{id}/architecture` | AST import dependency graph (nodes & line-cited edges) |
| `GET` | `/repositories/{id}/files` | Indexed file list with SHA-256 hashes and symbol counts |
| `GET` | `/repositories/{id}/files/content` | Exact 1-based line slice (`path`, `start_line`, `end_line`) |
| `POST` | `/repositories/{id}/sync` | Incremental SHA-256 / commit-SHA sync |
| `POST` / `GET` | `/repositories/{id}/questions` | Evidence-backed Q&A and saved question history |
| `POST` | `/repositories/{id}/agent/questions` | Bounded Google ADK agent investigation |
| `GET` | `/eval/results` | 60-question benchmark metrics and failure cases (`eval/results.json`) |

---

## Verification

```bash
python -m pytest -q
python -m compileall -q app scripts eval
node --check frontend/app.js
cd web && npm run build && cd ..
python -m eval.verify_dataset --repos-dir .cache --clone-missing
python -m eval.run_eval --repos-dir .cache --clone-missing --mode both --min-file-at-1 0.70 --min-span-at-1 0.60 --min-validity 0.99
```

---

## Honest Limitations

- **Span localization vs. answer entailment**: The 60-question benchmark measures whether RepoLens locates the right declaring file and line range (`65.0%` Span-Hit@1—5 percentage points above the `60.0%` CI gate—and `95.0%` Recall@5). When a generative model summarizes retrieved code, RepoLens does not formally prove prose entailment—it surfaces exact verified spans so a reviewer can check the code directly, and reports retrieval score as match relevance rather than answer probability.
- **Language depth**: AST symbol extraction, class/sequence diagrams, semantic diffs, and import graphs are deep for Python; JavaScript/TypeScript imports use regex matching (without TypeScript AST symbol extraction yet), and other supported extensions use line-block chunking.
- **Database verification scope**: The Alembic migration (`b4e7c9d12a34`) adding `commit_sha`, `indexed_scope`, `symbol_name`, `docstring`, and `source_files` was verified via PostgreSQL offline SQL DDL generation (`alembic upgrade head --sql`) and SQLite integration tests; a live PostgreSQL/pgvector server was not started in this verification environment, and Postgres `sync` performs a full reindex whereas SQLite performs incremental SHA-256 diffing.
- **Local workspace default**: The zero-Docker SQLite workspace runs offline lexical+AST retrieval by default (dense embeddings optional via `--embeddings`).
- **Public deployment hardening**: Public deployments should keep `DEMO_READ_ONLY=true` or add authentication and rate limiting before enabling untrusted repository indexing.
