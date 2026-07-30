# 🔍 RepoLens

**AI-Powered Code Intelligence** – Ingest GitHub repositories and ask natural-language questions about the code using Retrieval-Augmented Generation (RAG) or an interactive **Google ADK (Agent Development Kit)** code-investigation agent.

---

## 🏗️ Architecture

```
Client (Frontend / API / CLI)
     │  HTTP / JSON
     ▼
┌─────────────────────────────────────────────────────────────┐
│  FastAPI (async)                                            │
│  ├── /api/v1/repositories/{id}/questions        (Classic RAG)│
│  └── /api/v1/repositories/{id}/agent/questions  (ADK Agent)  │
└────────┬──────────────────────────────────────────┬─────────┘
         │                                          │
  ┌──────▼──────┐   ┌──────────────┐         ┌──────▼─────────────┐
  │ PostgreSQL  │   │ Celery +     │         │ Google ADK Agent   │
  │ + pgvector  │   │ Redis        │         │ repolens_code_agent│
  └─────────────┘   └──────────────┘         └──────┬─────────────┘
                                                    │
                                             ┌──────▼─────────────┐
                                             │ Vertex AI (ADC) /  │
                                             │ Gemini (Configurable)│
                                             └────────────────────┘
```

---

## 🤖 What Google ADK Adds

RepoLens includes an experimental **Google ADK Agent** endpoint (`POST /api/v1/repositories/{repository_id}/agent/questions`).
Unlike the classic single-pass RAG endpoint, the ADK agent:
1. **Actively Investigates**: Dynamically selects tools to search code, list files, and read exact line ranges rather than receiving a static pre-assembled context window.
2. **Repo-Bound Tools**: Tools are bound to the repository context in the API route, preventing the LLM from accessing arbitrary repositories or executing shell/code commands.
3. **Grounding & Citations**: Strictly required to cite file ranges (e.g. `app/main.py:L1-20`) and state when evidence is insufficient.

---

## ⚖️ Classic RAG vs ADK Agent Mode

| Metric / Feature          | Classic RAG Endpoint                        | Google ADK Agent Endpoint                   |
|---------------------------|---------------------------------------------|---------------------------------------------|
| **Endpoint**              | `POST /repositories/{id}/questions`         | `POST /repositories/{id}/agent/questions`   |
| **Context Assembly**      | Static single-pass pgvector retrieval       | Dynamic multi-step tool investigation       |
| **Tool Selection**        | None (Pre-retrieved top-k chunks)          | Autonomous (`search_code`, `read_file_range`)|
| **Latency**               | Low (Single LLM call)                       | Higher (Multi-step tool calls + reasoning)  |
| **Citation Precision**    | Chunk-level line boundaries                 | Exact file & line range citations           |
| **Auth Requirement**      | Gemini API Key / Vertex AI                  | Mandatory Vertex AI ADC in production       |

---

## 🚀 Quick Start (Local Docker & Agent Execution)

### Prerequisites
- Docker & Docker Compose
- Python 3.11+
- Google Cloud Vertex AI ADC or Gemini API Key

### 1. Clone & Configure
```bash
git clone https://github.com/Sachin-1712/RepoLens.git
cd RepoLens
cp .env.example .env
```

### 2. Authentication Configuration
- **Production (Mandatory)**: Set `USE_VERTEX_AI=true`, `GCP_PROJECT=your-project-id`, `GCP_LOCATION=us-central1` and authenticate via Application Default Credentials:
  ```bash
  gcloud auth application-default login
  ```
- **Local Development Fallback**: Set `GEMINI_API_KEY=your_key` in `.env`.

### 3. Start Services
```bash
docker compose up --build -d
```

### 4. Example ADK Agent Request

```bash
curl -X POST "http://localhost:8000/api/v1/repositories/1/agent/questions" \
  -H "Content-Type: application/json" \
  -d '{"question": "What database models are defined in this repository?"}'
```

**Response Payload:**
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

### 5. Local RAG vs Agent Comparison Script

Run the comparison benchmark script against an ingested repository:

```bash
python scripts/compare_rag_vs_agent.py --base-url http://localhost:8000 --repo-id 1
```

---

## 📡 API Endpoints List

All endpoints are prefixed with `/api/v1`.

| Method   | Endpoint                                   | Description                               |
|----------|--------------------------------------------|-------------------------------------------|
| `POST`   | `/repositories`                            | Add a new repository and queue analysis   |
| `GET`    | `/repositories`                            | List all repositories                     |
| `GET`    | `/repositories/{repo_id}`                  | Get repository details                    |
| `PUT`    | `/repositories/{repo_id}`                  | Update / re-analyse a repository          |
| `DELETE` | `/repositories/{repo_id}`                  | Delete a repository and associated data   |
| `POST`   | `/repositories/{repo_id}/questions`        | Ask a question using classic RAG          |
| `POST`   | `/repositories/{repo_id}/agent/questions`  | Ask a question using Google ADK Agent     |
| `GET`    | `/repositories/{repo_id}/questions`        | Get question history for a repository     |
| `GET`    | `/questions/{question_id}`                 | Get a single question with full answer    |
| `DELETE` | `/questions/{question_id}`                 | Delete a question                         |
| `GET`    | `/repositories/{repo_id}/analysis`         | Get analysis job status                   |
| `GET`    | `/repositories/{repo_id}/statistics`       | Get code statistics (functions, classes)  |
| `GET`    | `/health`                                  | Service health check                      |

---

## ⚠️ Limitations & Security Guidelines

- **Read-Only Tools**: Agent tools cannot execute arbitrary repository code, run shell commands, or write to disk.
- **Path Resolution**: Path queries are canonicalized using `Path.resolve()` to prevent symlink traversal escaping the repository directory.
- **Resource Constraints**: Tool call depth is capped at 5 calls and timeout set to 30 seconds per request to prevent infinite reasoning loops.

