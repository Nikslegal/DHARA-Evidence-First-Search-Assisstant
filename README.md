# DHARA

**An Evidence-First Multilingual Conversational Banking Search Assistant for AU Bank**

DHARA (Digital Help and Retrieval Assistant) is a prototype that retrieves source-backed information, prepares citations, and checks generated claims before returning a banking answer. When usable evidence is missing or cannot be verified, the response is an explicit abstention. The project is designed around provenance and safe failure; it is not an official AU Bank service.

- **Live frontend:** [dhara-evidence-first-search-assisst.vercel.app](https://dhara-evidence-first-search-assisst.vercel.app/)
- **Repository:** [Nikslegal/DHARA-Evidence-First-Search-Assisstant](https://github.com/Nikslegal/DHARA-Evidence-First-Search-Assisstant)

## 1. Project Overview

The repository contains a React web client, a FastAPI backend, a crawler and indexing pipeline, evidence retrieval and verification components, PostgreSQL/pgvector support, and local evaluation utilities. The frontend deployment is confirmed on Vercel. The backend is not documented as a publicly deployed service: local Docker frontend, backend, and PostgreSQL execution have been verified, while a production backend endpoint is not confirmed.

The application can answer only from the corpus configured for its backend. AU Bank crawling access has not yet been granted, and this repository does not claim that real AU Bank pages or policies are currently indexed. Synthetic fixtures in tests are engineering fixtures, not official AU Bank information.

## 2. Problem Statement

Banking questions can involve fees, rates, eligibility, documents, and policy details that change over time. A conversational model can produce a fluent answer without reliable source support. Users also need to ask in different languages and understand where an answer came from.

DHARA addresses this prototype problem by retrieving evidence with provenance, tying claims to evidence references, validating support, and abstaining when the available material cannot support a response. Its quality still depends on an authorized, current source corpus and evaluation against reviewed questions and references.

## 3. Objectives and Solution

The prototype aims to:

- Accept user questions in English, Hindi, and Hinglish and allow automatic or explicit answer-language selection.
- Retrieve candidate passages using lexical and vector search, then combine rankings with Reciprocal Rank Fusion (RRF).
- Preserve source metadata from crawl through retrieval and citation preparation.
- Generate a structured answer from selected evidence and independently verify its claims.
- Return citations for accepted claims or abstain when evidence, provenance, generation, or verification is inadequate.
- Provide an authenticated dashboard for aggregate crawl/index status and a controlled refresh workflow.

## 4. Key Features

| Feature | Prototype behavior |
| --- | --- |
| English, Hindi, and Hinglish | Query and answer language options are supported. Hinglish is a user-facing language choice, not a separately guaranteed retrieval analyzer. |
| Automatic answer language selection | `requested_language="auto"` lets the answer-generation path select a response language. |
| Voice input | The browser Web Speech API can place an English (India) or Hindi transcript into the input. Availability depends on the browser and its speech service. |
| Conversational follow-up questions | The client sends up to six recent conversation messages as bounded context; the backend uses that context for follow-up resolution and generation. Conversation history is kept in the browser tab, not a server-side account store. |
| Evidence-first responses | The backend builds a provenance-checked evidence bundle before generation. |
| Source citations and provenance | Returned evidence/citations carry source details such as URL and available title, section, and page metadata. |
| Claim-level verification | Generated claims are checked against the prepared evidence; only accepted claims are exposed. |
| Safe abstention | Missing, invalid, or insufficient evidence yields an abstained answer. Operational failures return sanitized API errors. |
| Hybrid lexical and vector retrieval | PostgreSQL full-text search and pgvector cosine search feed RRF fusion. SQLite retrieval is also available for the local corpus path. |
| Admin dashboard and refresh workflow | Admin routes expose aggregate health, crawl and index metrics, refresh history, and refresh jobs. Refresh execution is process-local and not a distributed scheduler. |

## 5. System Architecture

```mermaid
flowchart LR
    U[User] --> F[React frontend]
    F -->|Chat request and bounded history| API[FastAPI backend]
    F --> AD[Admin dashboard]
    AD -->|Bearer-authenticated admin calls| API
    API --> Q[Query validation and follow-up processing]
    Q --> H[Hybrid retrieval]
    H --> L[Lexical search<br/>PostgreSQL tsvector / SQLite FTS5]
    H --> V[Vector search<br/>pgvector / SQLite cosine]
    V --> E[Multilingual E5 embeddings<br/>384 dimensions]
    L --> R[RRF ranking]
    V --> R
    R --> P[Evidence preparation and provenance checks]
    P --> G[Answer generation<br/>configured Ollama provider]
    G --> C[Claim-level verification]
    C -->|supported claims and citations| A[Verified answer with citations]
    C -->|unsupported or insufficient evidence| S[Safe abstention]
    DB[(PostgreSQL)] --- L
    DB --- V
    M[(Source metadata<br/>URL, title, section/page, hash, fetch time)] --> P
    P --> M
```

The crawler and indexer currently persist to SQLite. The explicit publishing utility copies crawl state, documents, pages, chunks, and valid embeddings to PostgreSQL; application startup does not perform this publish. PostgreSQL lexical search uses `tsvector`/GIN, while vector retrieval uses a nullable 384-dimensional pgvector column. The browser admin dashboard calls protected admin endpoints; it does not access the database directly.

## 6. Complete Request and Response Workflow

1. The frontend sends a chat request to `POST /api/v1/chat`, including the query, requested response language, and optionally bounded recent history.
2. FastAPI validates the request and applies a process-local chat rate limit.
3. The service resolves relevant follow-up context and runs hybrid retrieval against the configured runtime. PostgreSQL retrieval combines lexical and vector rankings using RRF; SQLite retrieval is supported by the local path.
4. Retrieved rows are matched to their source metadata. Evidence with invalid provenance is excluded and the evidence bundle is prepared for generation.
5. The configured answer provider (Ollama by default) receives the question and validated evidence and returns a structured draft.
6. Claim verification assesses generated claims against the evidence and resolves citations. The unchecked draft is not returned.
7. The API returns the verification result and evidence bundle. If evidence is absent or inadequate, the answer status is `abstained`; unavailable dependencies produce a sanitized error response.

## 7. Technology Stack

| Layer | Technologies |
| --- | --- |
| Frontend | React 19, TypeScript, Vite, browser Web Speech API where supported |
| API and orchestration | Python 3.11, FastAPI, Pydantic, SQLAlchemy |
| Crawl and extraction | `httpx`, Beautiful Soup, Trafilatura, PyMuPDF; scoped URL and robots checks |
| Local corpus | SQLite, including SQLite FTS5 retrieval |
| PostgreSQL corpus | PostgreSQL 16, Alembic, pgvector, `tsvector` and GIN lexical index |
| Embeddings | `intfloat/multilingual-e5-small`, 384 dimensions; configured backend may be PyTorch, ONNX, or Hugging Face Inference API |
| Answer generation | Ollama-compatible local/remote HTTP provider, default model configured in settings |
| Local orchestration | Docker Compose; Redis/Celery packages are present, but they do not make refresh a distributed worker today |
| Evaluation | Offline Python scripts that call a locally running chat API; a standalone HTML dashboard artifact |

## 8. Repository Structure

```text
.
├── backend/                 FastAPI application, pipeline, migrations, and tests
├── database/                PostgreSQL bootstrap SQL
├── docs/                    Admin, refresh, security, and handover documentation
├── evaluation/              Evaluation scripts, dashboard, and guide
├── frontend/                React and TypeScript client
├── infra/                   Local Compose file and production overlay
├── data/                    Local model, crawl, and report data (do not commit)
├── .env.example             Safe configuration template
└── README.md                Project overview and setup
```

Detailed guides: [backend](backend/README.md), [frontend](frontend/README.md), [evaluation](evaluation/README.md), [admin API](docs/admin_api.md), [admin setup](docs/admin_setup.md), [refresh pipeline](docs/refresh_pipeline.md), and [security threat model](docs/security_threat_model.md).

## 9. Data Ingestion and Indexing Pipeline

The ingestion path discovers sitemap URLs, applies configured host/scheme and robots rules, fetches eligible pages politely, extracts HTML/PDF text, and records crawl state and source metadata in SQLite. Text is normalized and divided into evidence-preserving chunks. The indexer creates passage embeddings and stores them with the SQLite chunks.

PostgreSQL population is a separate, explicit publishing operation. A PostgreSQL migration must be applied first; publishing validates its target identity and expected Alembic revision. A vector backfill utility is also available for PostgreSQL chunks that need embeddings. Neither application startup nor a Vercel frontend deployment crawls or indexes sources. Follow [backend/README.md](backend/README.md) for the publisher, backfill, and crawler/indexer commands.

No crawl/index coverage is claimed here. Before handling AU Bank information, obtain authorization, validate source scope and content, and measure coverage from actual pipeline output. Do not treat synthetic test fixtures as bank material.

## 10. Multilingual Embedding and Retrieval

The configured model identity is `intfloat/multilingual-e5-small`, with a 384-dimensional vector contract. Queries receive the `query: ` prefix and indexed passages receive `passage: `. The local PyTorch and ONNX adapters use token-state mean pooling with the attention mask and L2 normalization. The `hf_api` adapter uses a configured Hugging Face token and does not require local model weights for embedding calls. Backend selection is explicit; missing credentials or local assets and invalid backend settings fail rather than silently switching models.

PostgreSQL vector search compares normalized query vectors against stored vectors of the configured model and dimension. Lexical and vector candidate lists are combined with RRF. PostgreSQL's `simple` text-search configuration tokenizes text across scripts but is not a Hindi linguistic analyzer. Multilingual retrieval effectiveness must be assessed on an authorized, reviewed corpus.

The chat backend also requires its configured database and answer-generation service/model. A valid embedding backend alone does not make chat operational. With the default local PyTorch backend, model files must already exist at `EMBEDDING_MODEL_PATH`; Docker mounts those assets read-only. With `hf_api`, set `EMBEDDING_BACKEND=hf_api` and a secret `HF_API_TOKEN` on the backend host.

## 11. Evidence Validation and Answer Generation

Evidence preparation checks source provenance against configured allowed hosts and carries citation-ready metadata. The generator is asked for a structured answer grounded in those excerpts. Verification checks the generated claims and filters unsupported material; the API returns the verification result, not an unchecked draft. A response marked `answered` contains claims and their resolved citations. Abstentions carry a reason such as no evidence, invalid provenance, or insufficient evidence.

This is a fail-closed application design, not a guarantee that all semantic errors are impossible. Real-corpus quality, model behavior, source freshness, and verifier limitations need further evaluation. See [security documentation](docs/security_threat_model.md) and [evaluation methodology](docs/evaluation_methodology.md).

## 12. Admin Dashboard

The frontend's `#/admin` view uses a server-configured `ADMIN_BEARER_TOKEN`. Admin requests send it as an HTTP Bearer token; the backend uses constant-time comparison and applies a process-local limit to failed authentication attempts. If the server token is missing, admin endpoints report that authentication is not configured. Never put the token in a public frontend build or commit it.

Protected endpoints report API/storage health, aggregate SQLite crawl and index metrics, refresh job state/history, and PostgreSQL monitoring. The refresh workflow can run crawl, index, and optionally publish stages according to server settings and request options. It uses an in-process job lock/history, so operate one API worker for this workflow; it is not a durable distributed queue or active 24-hour scheduler. See [admin setup](docs/admin_setup.md), [admin API](docs/admin_api.md), and [refresh pipeline](docs/refresh_pipeline.md).

## 13. API Documentation and Endpoints

When the backend is running, FastAPI serves interactive OpenAPI documentation at `http://127.0.0.1:8000/docs` and the schema at `/openapi.json`.

| Method | Path | Access | Purpose |
| --- | --- | --- | --- |
| `GET` | `/health` | Public | Process liveness only; it does not prove database/model readiness. |
| `POST` | `/api/v1/chat` | Public, rate limited | Validated evidence-first chat request and verified response. |
| `GET` | `/api/admin/health` | Bearer token | Admin API, SQLite, and PostgreSQL health. |
| `GET` | `/api/admin/overview` | Bearer token | Aggregate dashboard overview. |
| `GET` | `/api/admin/crawl/stats` | Bearer token | Aggregate crawl counts and safe failure categories. |
| `GET` | `/api/admin/index/stats` | Bearer token | Aggregate document, chunk, and embedding metrics. |
| `GET` | `/api/admin/refresh/history` | Bearer token | Available refresh history. |
| `GET` | `/api/admin/refresh/{job_id}` | Bearer token | Refresh job status. |
| `POST` | `/api/admin/refresh` | Bearer token | Request a refresh job. |

See [docs/admin_api.md](docs/admin_api.md) for request details. The chat request supports `query`, `requested_language` (`auto`, `english`, `hindi`, or `hinglish`), `max_output_tokens`, and up to six history messages.

## 14. Local Installation and Setup

### Prerequisites

- Python 3.11 and the repository-root `.venv` described by [AGENTS.md](AGENTS.md).
- Node.js 20 or newer and npm for frontend development.
- Docker Compose for PostgreSQL and the containerized stack.
- An available Ollama service with the configured answer model for real chat generation.
- PostgreSQL schema and corpus data for PostgreSQL chat retrieval.
- The configured embedding resources: local model files for `pytorch` or `onnx`, or a valid `HF_API_TOKEN` for `hf_api`.

The repository does not include model weights or a production corpus. `.env.example` is a template, not a working credential set.

### Configure and start the local Docker stack

From the repository root, create `.env` only if it does not already exist and set private values such as `POSTGRES_PASSWORD`, `DATABASE_URL`, and `ADMIN_BEARER_TOKEN`:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Set up the embedding resources and Ollama model required by your chosen configuration before using chat. With the default Compose local-model setup, place the E5 files under `data/models/multilingual-e5-small` and make the configured Ollama model available on the host. Compose mounts model files read-only and connects the backend to host Ollama at `host.docker.internal:11434` by default.

Start the local stack:

```powershell
docker compose --env-file .env -f infra/docker-compose.yml up --build -d
```

The Compose file exposes PostgreSQL at `127.0.0.1:5433`, FastAPI at `127.0.0.1:8000`, and the Nginx frontend at `127.0.0.1:8080` by default. It starts PostgreSQL, runs Alembic migrations, then starts the backend and frontend. Check status with:

```powershell
docker compose --env-file .env -f infra/docker-compose.yml ps
```

For PostgreSQL and migrations only:

```powershell
docker compose --env-file .env -f infra/docker-compose.yml up -d postgres migrate
```

### Native backend and Vite frontend

Install the backend runtime requirements into the existing root virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Start Vite in another terminal:

```powershell
Set-Location frontend
npm install
npm run dev
```

Vite uses the repository-root environment file and defaults to `http://127.0.0.1:5173`; set `VITE_API_BASE_URL=http://127.0.0.1:8000` and allow that exact origin in `API_CORS_ORIGINS`. Native chat still needs a reachable configured database, embedding resources, and Ollama provider/model. See [backend/README.md](backend/README.md) for model, migration, and corpus preparation details.

## 15. Docker-based Execution

The local configuration is [`infra/docker-compose.yml`](infra/docker-compose.yml). It defines `postgres`, `migrate`, `backend`, and `frontend`. The database volume is named `dhara_postgres_data`. PostgreSQL is not published beyond loopback; the backend and frontend are also loopback-bound by default. Nginx serves the frontend on port 8080 and proxies `/api/` and `/health` to the backend.

Stop the stack without deleting its database volume:

```powershell
docker compose --env-file .env -f infra/docker-compose.yml down
```

The production overlay [`infra/docker-compose.production.yml`](infra/docker-compose.production.yml) removes published database and backend ports and binds the frontend to `0.0.0.0:8080` by default. It requires Compose v2.24.4 or newer and a reachable Ollama endpoint:

```powershell
docker compose --env-file .env -f infra/docker-compose.yml -f infra/docker-compose.production.yml up --build -d
```

This overlay is a deployment configuration, not evidence that a public backend is deployed. Configure TLS at an ingress/reverse proxy and keep the database private.

## 16. Testing and Evaluation

Backend unit tests are under `backend/tests/`; frontend tests are run by its npm script. Offline evaluation scripts call a live local API and therefore require backend dependencies and services. Examples:

```powershell
.\.venv\Scripts\python.exe -m pytest backend\tests -q
Set-Location frontend
npm test
```

Some PostgreSQL integration tests require an explicitly configured, dedicated test database and are not fully offline. Do not run them against a development or production database. The evaluation scripts and dashboard have limitations documented in [evaluation/README.md](evaluation/README.md); their output is not an official benchmark. Do not quote the dashboard's static numbers as measured results.

## 17. Vercel Deployment

The confirmed public deployment is the frontend at [dhara-evidence-first-search-assisst.vercel.app](https://dhara-evidence-first-search-assisst.vercel.app/). The repository does not confirm a publicly deployed production backend. A frontend deployment alone does not provide chat, corpus, database, model, or admin services.

The frontend reads `VITE_API_BASE_URL` at build time (see [frontend/README.md](frontend/README.md)). To use a separately hosted backend, configure the deployed frontend with that backend's public HTTPS base URL and configure the backend CORS allowlist for the exact Vercel origin. Do not store admin tokens or backend credentials in `VITE_*` variables; those values are public in browser assets. Keep all secrets on the backend. This setup guidance does not imply that such a backend is currently deployed.

## 18. Backend Deployment Requirements

A running backend needs a compatible Python environment and installed runtime dependencies, a reachable configured database with the Alembic schema, and the resources for its selected embedding and generation providers. For PostgreSQL chat, use PostgreSQL with the pgvector extension and apply migrations. For default local PyTorch embeddings, provision the E5 model directory. ONNX requires its configured ONNX model and tokenizer assets. The `hf_api` embedding backend requires a server-side Hugging Face token and network access. All modes retain the 384-dimensional E5 contract. Answer generation requires a reachable configured Ollama-compatible endpoint and model.

The standard `backend/requirements.txt` includes local model packages. [`backend/requirements-render.txt`](backend/requirements-render.txt) is a slim alternative that excludes PyTorch, Transformers, and ONNX Runtime; select `hf_api` and supply its credentials when using it. This dependency list does not itself deploy or configure a backend. Database migrations, authorized corpus loading, secrets, provider availability, health monitoring, and a suitable hosting plan remain deployment responsibilities.

## 19. Security and Data Protection

- Keep `.env`, credentials, model files, database volumes, crawl data, generated indexes, and private source data out of Git. The `.gitignore` and `.dockerignore` are intended to exclude local/private artifacts; review them before adding data.
- Never put `ADMIN_BEARER_TOKEN`, `HF_API_TOKEN`, database credentials, or other server secrets in source code or frontend `VITE_*` variables.
- Configure explicit CORS origins. The backend rejects wildcard CORS origins.
- Keep PostgreSQL private and use TLS at the public ingress. Use strong credentials and URL-encode reserved characters in database URLs as required.
- Crawler scope, robots handling, limits, and provenance checks are part of the protection boundary. Crawl only authorized public sources.
- Treat the admin bearer credential as privileged. Admin endpoints are aggregate-oriented but can start refresh jobs.
- The chat rate limiter and admin failed-authentication limiter are process-local; they do not coordinate across multiple workers.

Review [docs/security_audit.md](docs/security_audit.md), [docs/security_threat_model.md](docs/security_threat_model.md), and [docs/security_test_plan.md](docs/security_test_plan.md) for more detail.

## 20. Current Prototype Status and Limitations

- A Vercel frontend deployment is confirmed. A public production backend deployment is not confirmed.
- Local Docker frontend, backend, and PostgreSQL execution has been verified. A successful health response is process liveness only; it does not establish model, corpus, or chat readiness.
- PostgreSQL chat retrieval, source-metadata loading, evidence preparation, generation, and claim verification are implemented. Crawler and indexer persistence remains SQLite-based; publishing to PostgreSQL is manual/explicit.
- The repository does not claim real AU Bank crawl or indexing coverage. AU Bank crawling access has not yet been granted. Engineering and synthetic test data do not represent official bank facts.
- Hindi/Hinglish retrieval quality needs evaluation on an authorized corpus; PostgreSQL `simple` full-text search is not a Hindi analyzer.
- Answer quality depends on evidence freshness, embedding/generation configuration, provider availability, and verification behavior. No answer can be treated as official financial advice or a substitute for checking current bank sources.
- The refresh worker and history are process-local. Redis/Celery dependencies and settings do not mean distributed scheduling is operational.
- The standalone HTML evaluation dashboard contains static claims and numbers that are not generated or substantiated by the current scripts. Use measured outputs only after reviewing the method, corpus, and results.

## 21. Future Improvements

Planned work should be prioritized after access to an authorized corpus and clear deployment requirements:

- Obtain and document authorization, build a reproducible crawl/index process, and publish measured source coverage and freshness.
- Create a human-reviewed multilingual query/reference set and report reproducible retrieval, answer, citation, abstention, safety, and latency results.
- Improve Hindi/Hinglish lexical retrieval and evaluate embedding/provider behavior across scripts and banking terminology.
- Add durable distributed refresh jobs and locking before operating multiple API workers or a scheduled refresh.
- Deploy and monitor a secured backend, database, embedding/generation providers, and operational backups; configure the frontend with its HTTPS API URL.
- Replace static evaluation claims with artifacts generated from reproducible runs and reviewed evidence.

These are future steps, not claims of current implementation or measured quality.

## 22. Project Links

- [Live frontend](https://dhara-evidence-first-search-assisst.vercel.app/)
- [GitHub repository](https://github.com/Nikslegal/DHARA-Evidence-First-Search-Assisstant)
- [Backend guide](backend/README.md)
- [Frontend guide](frontend/README.md)
- [Evaluation guide](evaluation/README.md)
- [Admin API guide](docs/admin_api.md)
- [Security threat model](docs/security_threat_model.md)
