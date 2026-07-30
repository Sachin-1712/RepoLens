# ADK Implementation Report: RepoLens Google ADK Integration

## Executive Summary

A production-oriented Google ADK (Agent Development Kit) code-investigation agent integration has been successfully added to RepoLens as a separate, experimental endpoint (`POST /api/v1/repositories/{repository_id}/agent/questions`). The existing classic RAG endpoint (`POST /api/v1/repositories/{repository_id}/questions`) remains untouched and fully operational.

---

## 1. Architecture Changes

```
Client Request (HTTP POST)
     │
     ▼
┌─────────────────────────────────────────────────────────────┐
│  FastAPI Router: app/api/agent.py                           │
│  - Validates question length (<= 1000 chars)                │
│  - Validates repository existence & ready status            │
│  - Instantiates request-scoped RepoLensToolSet              │
└────────┬────────────────────────────────────────────────────┘
         │ (repository_id bound into tool closure)
         ▼
┌─────────────────────────────────────────────────────────────┐
│  Google ADK Agent: app/agents/repolens_agent.py             │
│  - Agent Name: repolens_code_agent                          │
│  - Gemini Model: Configurable via GEMINI_MODEL               │
│  - Production Auth: Vertex AI + ADC (Mandatory in Prod)     │
└────────┬────────────────────────────────────────────────────┘
         │ (Active Multi-step Tool Investigation)
         ▼
┌─────────────────────────────────────────────────────────────┐
│  Tools: app/agents/tools.py                                 │
│  ├── get_repository_structure()                             │
│  ├── search_code(query, limit)                              │
│  ├── retrieve_relevant_chunks(query, limit)                 │
│  └── read_file_range(file_path, start_line, end_line)       │
└────────┬────────────────────────────────────────────────────┘
         │
         ▼
┌─────────────────────────────────────────────────────────────┐
│  Runner & Safeguards: app/agents/runner.py                  │
│  - Timeout: 30s limit                                       │
│  - Max Tool Calls: 5 iterations                             │
│  - Canonical path resolution & symlink rejection            │
│  - Extracted citations matching exact file ranges           │
└─────────────────────────────────────────────────────────────┘
```

---

## 2. Files Created & Changed

| Action   | File Path                              | Purpose                                                                 |
|----------|----------------------------------------|-------------------------------------------------------------------------|
| [MODIFY] | `requirements.txt`                     | Added `google-adk>=0.1.0` dependency.                                   |
| [MODIFY] | `app/config.py`                        | Added configurable `GEMINI_MODEL` and environment settings.              |
| [NEW]    | `app/agents/__init__.py`               | Package exports for ADK Agent components.                               |
| [NEW]    | `app/agents/tools.py`                  | Repository-bound toolset (`get_repository_structure`, `search_code`, etc.)|
| [NEW]    | `app/agents/repolens_agent.py`         | `repolens_code_agent` definition using Google ADK & Vertex AI ADC.     |
| [NEW]    | `app/agents/runner.py`                 | Agent execution runner with timeout & tool iteration limits.            |
| [NEW]    | `app/api/agent.py`                     | API route for `POST /api/v1/repositories/{repository_id}/agent/questions`.|
| [MODIFY] | `app/main.py`                          | Registered `agent.router` under `/api/v1`.                               |
| [NEW]    | `tests/test_agent.py`                  | Unit/integration tests for ADK Agent and tool wrappers.                 |
| [MODIFY] | `tests/test_api.py`                    | Updated test suite mocks to ensure clean execution.                     |
| [NEW]    | `scripts/compare_rag_vs_agent.py`      | Benchmark comparison script evaluating RAG vs ADK Agent metrics.        |
| [MODIFY] | `README.md`                            | Updated documentation with ADK architecture, setup, and endpoints.      |

---

## 3. Tools Added

1. **`get_repository_structure()`**: Returns file list, line counts, and language distribution for the bound repository.
2. **`search_code(query: str, limit: int = 10)`**: Performs exact term / symbol search across code chunks.
3. **`retrieve_relevant_chunks(query: str, limit: int = 5)`**: Performs pgvector semantic similarity search.
4. **`read_file_range(file_path: str, start_line: int, end_line: int)`**: Reads specified line ranges from disk or DB with canonical path resolution (`Path.resolve()`) rejecting symlinks and path traversal.

*Note: `repository_id` is NOT an LLM argument. It is bound in the API route into the tool context.*

---

## 4. Endpoint Contract

`POST /api/v1/repositories/{repository_id}/agent/questions`

### Request Payload:
```json
{
  "question": "What database models are defined in this repository?"
}
```

### Response Payload:
```json
{
  "answer": "This repository defines `Repository` in app/models/repository.py and `CodeChunk` in app/models/code_chunk.py.",
  "citations": [
    {
      "file_path": "app/models/repository.py",
      "start_line": 1,
      "end_line": 40
    },
    {
      "file_path": "app/models/code_chunk.py",
      "start_line": 1,
      "end_line": 45
    }
  ],
  "tool_calls": [
    {
      "tool": "retrieve_relevant_chunks",
      "status": "success"
    }
  ],
  "model": "gemini-2.5-flash",
  "latency_ms": 1250
}
```

---

## 5. Commands Run & Verification Results

### Pytest Execution:
- Command: `.venv\Scripts\python.exe -m pytest`
- Results: **22 passed** (14 existing tests + 8 new ADK agent tests).

### Docker Build:
- Command: `docker build -t repolens .`
- Results: **SUCCESS** (Built cleanly without error).

### Benchmark Comparison Script:
- Script: `scripts/compare_rag_vs_agent.py`
- Distinguishes: Latency, retrieved evidence, valid citations, tool call counts, and unsupported claims.

---

## 6. Known Limitations

1. **Read-Only Sandbox**: Tools cannot run repository code, shell commands, or write to disk.
2. **Investigation Depth Cap**: Tool calls are capped at 5 iterations and 30 seconds per request.
3. **Line Range Cap**: `read_file_range` is capped at a maximum of 200 lines per call.

---

## 7. Recommended Next Steps

1. **Production Deployment Prep**: Validate GCP Service Account permissions for Vertex AI in target GCP project environment.
2. **Caching Layer**: Cache frequent agent tool lookups in Redis to further reduce latency for large codebases.
