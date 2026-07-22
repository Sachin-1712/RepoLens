# 🔍 RepoLens

**AI-Powered Code Intelligence** – Ingest GitHub repositories and ask natural-language questions about the code using Retrieval-Augmented Generation (RAG).

---

## 🏗️ Architecture

```
Client (Postman / Frontend / Swagger)
    │  HTTP/JSON
    ▼
┌─────────────────────────┐
│  FastAPI (async)        │ ← API Layer
│  ├── /api/v1/repositories
│  ├── /api/v1/questions
│  └── /api/v1/analysis   │
└────────┬────────────────┘
         │
  ┌──────▼──────┐    ┌──────────────┐
  │ PostgreSQL  │    │ Celery +     │
  │ + pgvector  │    │ Redis        │
  └─────────────┘    └──────┬───────┘
                            │
                     ┌──────▼───────┐
                     │  Gemini LLM  │
                     │  (API)       │
                     └──────────────┘
```

## 🚀 Quick Start (Local Docker Execution)

### Prerequisites
- Docker & Docker Compose
- Git
- Internet connection (to download Docker images and clone Git repositories)
- Gemini API Key

### 1. Clone & Configure
```bash
git clone https://github.com/Sachin-1712/RepoLens.git
cd RepoLens
cp .env.example .env
```
*(Update `.env` with your `GEMINI_API_KEY`).*

### 2. Start Services
```bash
docker compose up --build -d
```

### 3. Verify Health and Database
Ensure the application is running:
- **Health Check:** `curl http://localhost:8000/api/v1/health`
- **Swagger UI:** [http://localhost:8000/docs](http://localhost:8000/docs)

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
| `POST`   | `/repositories/{repo_id}/questions`        | Ask a question about a repository         |
| `GET`    | `/repositories/{repo_id}/questions`        | Get question history for a repository     |
| `GET`    | `/questions/{question_id}`                 | Get a single question with full answer    |
| `DELETE` | `/questions/{question_id}`                 | Delete a question                         |
| `GET`    | `/repositories/{repo_id}/analysis`         | Get analysis job status                   |
| `GET`    | `/repositories/{repo_id}/statistics`       | Get code statistics (functions, classes)  |
| `GET`    | `/health`                                  | Service health check                      |

---

## ⚠️ Important Notes

- **Storage Warning:** Ingestion stores cloned repositories locally in `/tmp/codequery_repos` and text embeddings in the PostgreSQL database. **Please use reasonably sized repositories to prevent disk usage spikes.**
