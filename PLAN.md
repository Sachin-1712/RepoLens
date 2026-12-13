# RepoLens Elevation Plan — Evidence Workspace

Grounded in [AUDIT.md](AUDIT.md) and [RESEARCH.md](RESEARCH.md).

## Diagnosis & Positioning

- **Audit baseline (`ec6b639`)**: `ChunkingService` emitted overlapping class/method AST ranges, dropped module-level gaps, stripped leading indentation on first lines, and depended on naive vector chunk retrieval. Three tests in `tests/test_agent.py` failed without API keys because `RepoLensAgent._init_genai_client()` instantiated `genai.Client()` eagerly. No `commit_sha`, full `source_files` persistence, CI gate, or independent line-level accuracy eval existed.
- **Competitive positioning (`RESEARCH.md`)**: Source links are table stakes across Code Wiki, DeepWiki, and Dosu. Where users still hesitate is cost of verification, silent scope omissions, and revision drift. RepoLens competes on **inspectable, reproducible evidence**: every claim links to verified 1-based line ranges at a pinned commit SHA, alongside transparent indexed scope, real AST module docs and import graphs, and a CI-enforced citation-accuracy regression gate.

---

## Prioritized Milestones

| Milestone | Scope | Acceptance Criteria |
| --- | --- | --- |
| **M1: Evidence & Indexing Core** | Fix AST chunk offsets/indentation/POSIX paths; store `SourceFile` snapshots, `commit_sha`, `indexed_scope`, and `symbol_name`/`docstring`; add span verifier, hybrid AST-symbol + code-BM25 `EvidenceRetriever`, `BaselineChunkRetriever`, AST docs/import graph builder, hash-based incremental `reindexer`, and zero-Docker SQLite `LocalWorkspaceStore`; fix uncredentialed `RepoLensAgent` client init and `test_qa_engine.py`. | Existing 30 tests pass without cloud credentials; new unit tests verify chunk offsets, span slicing, architecture imports, incremental diffs, and local workspace indexing/Q&A. |
| **M2: Citation-Accuracy Eval & CI Gate** | Build 60-question benchmark across 3 pinned public repos (`psf/requests` @ `v2.32.3`, `pallets/flask` @ `3.1.0`, `pallets/click` @ `8.1.8`) with AST-verified ground-truth spans; implement `eval/verify_dataset.py`, `eval/metrics.py`, `eval/run_eval.py` (Baseline vs EvidenceRetriever), and `.github/workflows/ci.yml`. | Dataset passes AST/anchor verification; eval runs deterministically offline and fails CI if `File@1`, `Span-Hit@1`, or `Citation Validity` regresses below thresholds. |
| **M3: Workspace API, Incremental Sync & MCP** | Expose `/api/v1/repositories/{id}/{docs,architecture,files,files/content,sync}` backed by Postgres or `LocalWorkspaceStore`; add dependency-free stdio JSON-RPC 2.0 MCP server (`app/mcp_server.py`) and one-command local launcher (`scripts/run_local_demo.py`). | API endpoints return verified lines/docs/architecture and enforce path-traversal & read-only protections; MCP client tools pass end-to-end tests. |
| **M4: Self-Contained Evidence Studio UI** | Replace multi-page CDN-dependent UI with a fast, zero-CDN, accessible split-pane workspace (`Docs`, `Architecture` interactive SVG dependency graph, `Ask` + exact-line `Source Inspector` with commit SHA badge, indexed scope bar, and copyable citations). | `node --check frontend/app.js` passes; Playwright + headless Chrome verifies repo switching, docs citation inspection, interactive architecture graph, and Q&A evidence flow with zero page/console errors. |
| **M5: Integration, Docs & Pull Request** | Wire workspace router, schema fields, and `LocalWorkspaceStore` into `app/main.py` and existing routers; run full test suite and real eval; write honest `README.md` with measured metrics, positioning, and limitations; push `feat/evidence-workspace` and open PR. | All tests, eval gate, and UI checks pass after final edits; `README.md` reports only observed metrics; PR opened against `main`. |

---

## Frozen Interface Contracts (Wave 1 Parallel Workstreams)

### 1. Chunking & Evidence (`app/services/chunking.py`, `app/services/evidence.py`)

```python
@dataclass
class CodeChunkData:
    file_path: str          # POSIX forward slashes relative to repo_root
    chunk_text: str         # Exact original indentation preserved
    chunk_type: str         # "function" | "class" | "block"
    line_start: int         # 1-indexed inclusive (includes decorators for Python defs/classes)
    line_end: int           # 1-indexed inclusive
    language: str
    symbol_name: Optional[str] = None     # e.g. "Session.request"
    parent_symbol: Optional[str] = None   # e.g. "Session"
    signature: Optional[str] = None       # e.g. "def request(self, method, url, ...):"
    docstring: Optional[str] = None

@dataclass
class VerifiedCitation:
    file_path: str
    line_start: int
    line_end: int
    commit_sha: Optional[str] = None
    symbol_name: Optional[str] = None
    verified: bool = True
    evidence_type: str = "verified_span"   # "verified_span" | "retrieval_candidate"
    relevance_score: float = 1.0
    snippet: str = ""
```

- `ChunkingService.chunk_content(rel_path: str, content: str, language: str) -> List[CodeChunkData]`
- `slice_source_lines(source_content: str, start_line: int = 1, end_line: Optional[int] = None, max_lines: int = 400) -> Dict[str, Any]`
  returns `{"total_lines": int, "start_line": int, "end_line": int, "lines": [{"line_number": int, "text": str}], "content": str}`
- `verify_citation_span(source_content: Optional[str], file_path: str, line_start: int, line_end: int, commit_sha: Optional[str] = None, symbol_name: Optional[str] = None, relevance_score: float = 1.0, max_snippet_chars: int = 500) -> VerifiedCitation`

### 2. Retrieval (`app/services/retrieval.py`)

```python
@dataclass
class RetrievalCandidate:
    file_path: str
    line_start: int
    line_end: int
    score: float
    chunk_type: str = "block"
    symbol_name: Optional[str] = None
    parent_symbol: Optional[str] = None
    signature: Optional[str] = None
    docstring: Optional[str] = None
    snippet: str = ""
    language: str = "unknown"
    verified: bool = True
    evidence_type: str = "verified_span"
```

- `BaselineChunkRetriever.from_directory(repo_path: str | Path) -> BaselineChunkRetriever` with `.search(query: str, top_k: int = 5) -> List[RetrievalCandidate]`
- `EvidenceRetriever.from_directory(repo_path: str | Path, use_embeddings: bool = False) -> EvidenceRetriever` with `.search(query: str, top_k: int = 5) -> List[RetrievalCandidate]`

### 3. Docs, Architecture & Incremental Sync (`app/services/architecture.py`, `app/services/reindexer.py`)

- `build_repository_docs(source_files: Dict[str, str], commit_sha: Optional[str] = None, skipped_files: int = 0, languages: Optional[Dict[str, Any]] = None) -> Dict[str, Any]`
- `build_architecture_graph(source_files: Dict[str, str], commit_sha: Optional[str] = None) -> Dict[str, Any]`
- `compute_file_sha256(content: str) -> str`, `diff_file_hashes(existing: Dict[str, str], current: Dict[str, str]) -> FileDiff`, `needs_reindex(stored_sha: Optional[str], head_sha: Optional[str], force: bool = False) -> bool`

### 4. Local Workspace Store (`app/services/local_store.py`)

`LocalWorkspaceStore(db_path)` and `get_local_store() -> Optional[LocalWorkspaceStore]` (active only when `settings.ENABLE_LOCAL_STORE` is true):
- `index_local_repo(repo_path, name=None, repo_url=None, branch="main", use_embeddings=False) -> dict`
- `sync_repo(repo_id: int, force: bool = False) -> dict`
- `list_repositories(status_filter=None, search=None, limit=20, offset=0) -> dict`
- `get_repository(repo_id: int) -> Optional[dict]`
- `delete_repository(repo_id: int) -> Optional[dict]`
- `get_source_files(repo_id: int) -> List[dict]`
- `get_file_content(repo_id: int, file_path: str, start_line: int = 1, end_line: Optional[int] = None) -> Optional[dict]`
- `get_chunks(repo_id: int) -> List[dict]`
- `get_docs(repo_id: int) -> Optional[dict]`
- `get_architecture(repo_id: int) -> Optional[dict]`
- `search_code(repo_id: int, query: str, top_k: int = 5) -> Optional[dict]`
- `answer_question(repo_id: int, question: str, top_k: int = 5) -> Optional[dict]`
- `list_questions(repo_id: int, limit: int = 20, offset: int = 0) -> dict`
- `get_question(question_id: int) -> Optional[dict]`
- `delete_question(question_id: int) -> Optional[dict]`
- `get_statistics(repo_id: int) -> Optional[dict]`

### 5. Workspace REST API (`/api/v1/repositories/{repo_id}/...`)

- `GET /docs` -> `{repository_id, repository_name, commit_sha, indexed_scope, modules: [{file_path, language, line_count, module_docstring, symbols: [{name, qualified_name, kind, signature, docstring, line_start, line_end, parent_symbol}]}]}`
- `GET /architecture` -> `{repository_id, repository_name, commit_sha, nodes: [{id, label, group, language, line_count, symbol_count, in_degree, out_degree}], edges: [{source, target, line_number, statement}], summary: {node_count, edge_count, groups}}`
- `GET /files` -> `{repository_id, commit_sha, total_files, files: [{file_path, language, line_count, symbol_count, sha256}]}`
- `GET /files/content?path=...&start_line=1&end_line=...` -> `{repository_id, file_path, language, commit_sha, total_lines, start_line, end_line, lines: [{line_number, text}], symbols: [...], verified: bool}`
- `POST /sync?force=false` -> `{repository_id, status, commit_sha, previous_commit_sha, changed_files, added_files, deleted_files, unchanged_files, reindexed, message, job_id}`
