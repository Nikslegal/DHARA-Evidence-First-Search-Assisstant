# DHARA

DHARA is an evidence-first conversational search assistant for AU Bank
information. It accepts English, Hindi, and Hinglish queries, retrieves
source-backed passages, and returns claims with citations only when the
verification pipeline can support them. Otherwise, it abstains rather than
guessing.

## Project status and data availability

**PostgreSQL hybrid chat retrieval and source-metadata loading are implemented.**
The API's `ChatService` uses PostgreSQL lexical and vector retrieval, loads
metadata through the same PostgreSQL runtime, prepares provenance-checked
evidence, and runs answer generation and claim verification. The repository
includes opt-in synthetic PostgreSQL integration tests for this path, including
empty-retrieval abstention. Their presence does not mean they have been run
against PostgreSQL in every checkout; they require a dedicated test database.

Crawler and indexer persistence remain SQLite-based. An explicit,
transactional publishing command transfers crawl state, documents, PDF pages,
chunks, and validated embeddings into PostgreSQL; it is not run automatically
at application startup. A separate embedding-vector backfill utility remains
available for existing PostgreSQL chunks.

AU Bank crawling access has not yet been granted. This repository does not
claim that real AU Bank pages or policies are indexed or validated. Engineering
tests use synthetic fixtures only; those fixtures are not actual AU Bank
documents, policies, rates, or other bank facts.

## Architecture

| Area | Current implementation |
| --- | --- |
| Crawling and ingestion | Sitemap discovery, crawl policy checks, and document ingestion are implemented with SQLite persistence. |
| Extraction and chunking | HTML/PDF extraction, text cleaning and normalization, and evidence-preserving chunking prepare documents for indexing. |
| Embeddings | Local multilingual E5 generates normalized 384-dimensional passage and query embeddings. The SQLite indexer stores passage embeddings as JSON; a separate utility can copy validated embeddings into PostgreSQL `pgvector`. |
| PostgreSQL storage | Alembic migrations create the PostgreSQL schema, enable the `vector` extension, and add a nullable 384-dimensional vector column; an explicit publisher transfers the SQLite corpus. |
| Lexical retrieval | PostgreSQL uses a trigger-maintained `tsvector` column, a GIN index, and parameterized full-text search. |
| Vector retrieval | PostgreSQL uses pgvector cosine similarity over stored embeddings. |
| Hybrid retrieval | Lexical and vector rankings are fused using equal-weight Reciprocal Rank Fusion (RRF; default `rrf_k=60`). |
| ChatService and evidence | The service loads source metadata, prepares citation-ready evidence, generates a structured answer, and verifies claims against the evidence. |
| Safety behavior | Invalid provenance is excluded; insufficient or absent evidence results in abstention. The API returns the verified response shape, not an unchecked draft. |
| Frontend | A React, TypeScript, and Vite client calls the FastAPI chat endpoint and displays answers and citation evidence. |

PostgreSQL chat integration does not mean the crawler or indexing pipeline has
moved off SQLite. Publishing is a separate manual step; see the
[backend publishing guide](backend/README.md#sqlite-to-postgresql-publishing).
Retrieval quality for Hindi and Hinglish, in particular, still requires
evaluation against an authorized real corpus; PostgreSQL's `simple`
text-search configuration is not a Hindi linguistic analyzer.

## Technology

- Python 3.11, FastAPI, SQLAlchemy, and Alembic.
- PostgreSQL 16 with pgvector; `tsvector`/GIN lexical search.
- Local multilingual E5 embeddings (384 dimensions).
- Ollama-compatible local answer-generation provider.
- React, TypeScript, and Vite frontend.
- Docker Compose for local PostgreSQL.

## Quick start

Prerequisites: the repository-root Python virtual environment (`.venv`),
Node.js/npm for the frontend, Docker for PostgreSQL, and a locally available
Ollama service/model for chat generation. The configured E5 embedding model
must also already exist at `EMBEDDING_MODEL_PATH`; model loading is local-only
and the application does not download it. The quick start still needs a
separate model setup procedure for Ollama and E5 before chat generation and
retrieval can work.

1. From the repository root, create a local environment file if needed:

   ```powershell
   if (-not (Test-Path .env)) {
       Copy-Item .env.example .env
   }
   ```

   Set `POSTGRES_PASSWORD` and configure `DATABASE_URL` privately in `.env`.
   Compose publishes PostgreSQL on loopback port `5433` (container port `5432`),
   so the configured host connection must use port `5433`. Keep `.env`
   uncommitted and do not share its credentials.

2. Provision the E5 model under `data/models/multilingual-e5-small` and make
   the configured Ollama model available, then start all containers:

   ```powershell
   docker compose --env-file .env -f infra/docker-compose.yml up --build -d
   ```

Compose starts PostgreSQL, runs additive Alembic upgrades, starts FastAPI,
   and serves the production frontend at `http://127.0.0.1:8080`. PostgreSQL
   data stays in the named `dhara_postgres_data` volume.

3. For native backend development instead, start PostgreSQL and migrate with:

   ```powershell
   docker compose --env-file .env -f infra/docker-compose.yml up -d postgres migrate
   ```

   The chat endpoint is `POST /api/v1/chat`; `/health` is a liveness check, not
   a database or model readiness check. Without relevant authorized source
   documents, questions about AU Bank policy should result in abstention.

   Install backend requirements and start FastAPI in a separate terminal:

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
   ```

4. To run the frontend in Vite development mode, use a separate terminal:

   ```powershell
   Set-Location frontend
   npm install
   npm run dev
   ```

   The Vite configuration binds to `127.0.0.1:5173`. Configure the matching
   origin in `API_CORS_ORIGINS` if it is not already present in your local
   environment file. Set `VITE_API_BASE_URL=http://127.0.0.1:8000`. FAQ cards
   are demo query suggestions; clicking one submits its question to the real
   chat API. Conversation history is sent as bounded context only.

## Deployment notes

The frontend is a production static build served by Nginx. It proxies `/api/`
and `/health` to FastAPI on the internal Compose network, so browser requests
are same-origin and do not depend on container DNS. Terminate HTTPS at the
hosting platform's ingress or reverse proxy and expose only the frontend.
Keep PostgreSQL private, set credentials through platform secrets, and
URL-encode reserved characters in database credentials. The `migrate` service
runs Alembic upgrades before the backend starts; inspect existing schema state
before connecting to an existing database.

Use the production overlay with Compose v2.24.4 or newer:

```powershell
docker compose --env-file .env -f infra/docker-compose.yml -f infra/docker-compose.production.yml up --build -d
```

Set `LLM_OLLAMA_BASE_URL` to the private Ollama endpoint reachable from the
backend, `DHARA_FRONTEND_BIND=0.0.0.0` when the host ingress needs to reach the
frontend port, and `API_CORS_ORIGINS=[]` when browser traffic uses the Nginx
same-origin proxy. The production overlay removes published PostgreSQL and
backend ports; only the frontend is exposed. Configure TLS at the hosting
ingress.

The backend container requires E5 model files at
`data/models/multilingual-e5-small` (read-only mount) and an Ollama service
with the configured model. For a remote deployment, provide the model mount
and set `LLM_OLLAMA_BASE_URL` to an authorized reachable Ollama endpoint. The
Compose default targets a host Ollama process for local use; this project does
not include an Ollama container. Model weights must be provisioned separately.
No production AU Bank corpus is included or automatically published. Populate
PostgreSQL only from authorized source content through the documented
SQLite-to-PostgreSQL publishing pipeline. Until relevant evidence exists,
abstention is the expected response.

For component details, see the [backend guide](backend/README.md), [frontend
guide](frontend/README.md), and [evaluation guide](evaluation/README.md).
