# DHARA backend

Python 3.11 and FastAPI backend for DHARA, an evidence-first conversational
search assistant. The backend prepares source-backed evidence, generates a
candidate answer, and returns only the claim verifier's accepted answer or a
fail-closed abstention.

## Architecture

| Package | Responsibility |
| --- | --- |
| `app/api` | FastAPI routes and dependency injection |
| `app/core` | Shared environment-backed settings |
| `app/crawler` | Sitemap discovery and source collection |
| `app/extraction` | HTML and PDF text extraction |
| `app/ingestion` | Chunking, indexing, and passage embeddings |
| `app/retrieval` | SQLite FTS5 BM25, vector search, and RRF hybrid retrieval |
| `app/evidence` | Evidence preparation and citation provenance validation |
| `app/llm` | Async provider protocol and local Ollama HTTP adapter |
| `app/generation` | Evidence-grounded structured answer generation |
| `app/verification` | Claim-level evidence assessment and filtering |
| `app/services` | Chat pipeline orchestration |
| `app/schemas` | Shared request, response, and domain schemas |
| `app/models` and `app/database` | Persistence models and database utilities |

The database foundation supports an explicitly configured PostgreSQL URL and
an application-scoped SQLAlchemy engine/session factory. PostgreSQL schema
changes are managed with Alembic (`alembic -c backend/alembic.ini upgrade
head` from the repository root); `init_db()` is reserved for SQLite tests.
The current crawler, indexer, BM25/vector retrieval, and source-metadata paths
still use SQLite and will be moved in later migration phases. PostgreSQL setup
here does not yet make chat retrieval PostgreSQL-backed.

The chat flow is hybrid retrieval → source metadata loading → evidence
preparation → answer generation → claim verification. `GET /health` is a
liveness check only; it does not check database or model readiness.

## Prerequisites

- Python 3.11.9 and the repository-root `.venv`.
- A configured SQLite corpus at `CRAWLER_SQLITE_PATH` for retrieval. The default
  is `data/crawl/dhara_crawl.db`.
- Local multilingual E5 model files for vector retrieval. Runtime model loading
  uses local files and does not download them.
- Ollama and the configured local generation model for chat inference. The
  application does not download an Ollama model.

No live AU Bank corpus or successful real Ollama inference is assumed by this
documentation. The API and backend tests use offline fixtures and fake
providers where appropriate.

## Installation and environment

Run commands from the repository root. If you do not already have a local
`.env`, copy the example; keep `.env` local and never commit it:

```powershell
Copy-Item .env.example .env
```

Install the backend requirements into the existing repository virtual
environment:

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```

Settings are read from the repository-root `.env`. Relevant names include:

| Setting | Purpose | Default |
| --- | --- | --- |
| `API_CORS_ORIGINS` | Explicit browser origins; JSON array, no wildcard | `[]` |
| `CRAWLER_SQLITE_PATH` | SQLite corpus path | `data/crawl/dhara_crawl.db` |
| `EMBEDDING_MODEL_PATH` | Local E5 model directory | `data/models/multilingual-e5-small` |
| `LLM_OLLAMA_BASE_URL` | Local Ollama endpoint; loopback HTTP only | `http://127.0.0.1:11434` |
| `LLM_OLLAMA_MODEL` | Locally installed Ollama model name | `qwen3.5:4b-q4_K_M` |
| `LLM_OLLAMA_TIMEOUT_SECONDS` | Ollama request timeout | `120.0` |

Configure CORS with the exact origin shown by the frontend development server.
For example, if Vite reports `http://localhost:5173`, use:

```dotenv
API_CORS_ORIGINS=["http://localhost:5173"]
```

The frontend scaffold has a Vite `dev` script but no Vite configuration fixing
its host or port. Use the actual origin printed by Vite. `localhost` and
`127.0.0.1` are different browser origins and must be listed separately if both
are used. Do not add a wildcard origin. The frontend API base URL is configured
separately as `VITE_API_BASE_URL` in the root example environment file.

### Local E5 model setup

Passage indexing and vector search require local files for
`intfloat/multilingual-e5-small` (approximately 500 MB). Downloading is an
explicit setup action; normal application requests do not download the model:

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\.venv\Scripts\hf.exe download intfloat/multilingual-e5-small config.json model.safetensors tokenizer.json tokenizer_config.json special_tokens_map.json sentencepiece.bpe.model --local-dir data\models\multilingual-e5-small
```

The indexer can be run from the backend directory after the required local data
and model are available:

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m app.ingestion.indexer
```

Do not run the indexer against a database unless that is the intended target.

## Start the API

From the repository root, run:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

The import path is `app.main:app`; the application factory is
`app.main:create_app`. The command binds only to loopback. Uvicorn owns the
server process, and the app lifespan closes an application service if it owns a
long-lived closeable resource. `ChatService` creates and closes its provider
per chat request.

## Endpoints

### Health

```powershell
Invoke-RestMethod -Method Get -Uri http://127.0.0.1:8000/health
```

Expected response:

```json
{"status":"ok"}
```

### Chat

```powershell
$body = @{ query = "What does the available evidence say?"; requested_language = "auto" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/chat -ContentType "application/json" -Body $body
```

The response follows `ChatResponse`, containing `verification` and `evidence`.
Use `verification.answer` as the final answer; `rejected_claims`,
`unresolved_claims`, and other verification details are audit fields. If
verification cannot support an answer, the response contains an abstention.
The API does not return the raw generated `AnswerResponse` as its final answer.

Interactive Swagger UI: <http://127.0.0.1:8000/docs>

OpenAPI JSON: <http://127.0.0.1:8000/openapi.json>

## Tests and checks

From the repository root:

```powershell
.\.venv\Scripts\python.exe -m pytest backend\tests -q
.\.venv\Scripts\python.exe -m compileall -q backend\app backend\tests
git diff --check
```

Backend tests are designed to run offline; they do not require a live bank
website or a running Ollama model.

## Known limitations

- A local SQLite corpus and local E5 model are required for retrieval. Their
  presence does not imply that live AU Bank pages have been indexed.
- Chat inference requires the configured Ollama model to be installed locally.
  Real Ollama inference has not been validated here; unavailable provider
  services are reported as errors rather than successful answers.
- Claim verification is model-assisted and is not a guarantee of semantic
  correctness or truth.
- `/health` reports process liveness, not readiness of SQLite, embeddings, or
  Ollama.
- CORS allows no browser origins by default. Configure each development or
  deployment origin explicitly before browser clients call the API.
