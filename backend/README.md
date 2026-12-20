# DHARA backend

The Python 3.11 / FastAPI backend implements DHARA's evidence-first chat
pipeline. Chat queries may request automatic language selection, English, Hindi,
or Hinglish. The backend retrieves passages, validates their provenance,
generates a structured draft, and returns only claims accepted by verification.
When evidence is missing, invalid, or insufficient, it abstains.

## Architecture

| Package | Responsibility |
| --- | --- |
| `app/api` | FastAPI endpoints, dependency injection, and sanitized HTTP errors |
| `app/core` | Environment-backed settings |
| `app/crawler` | Sitemap discovery, host and URL-scope checks, robots evaluation, and polite fetching |
| `app/extraction` | HTML and PDF text extraction |
| `app/ingestion` | Text preparation, evidence-preserving chunking, SQLite persistence, and passage embeddings |
| `app/retrieval` | SQLite and PostgreSQL lexical/vector retrieval, hybrid ranking, and embedding backfill |
| `app/evidence` | Evidence preparation and citation/provenance validation |
| `app/llm` | Async provider protocol and local Ollama HTTP adapter |
| `app/generation` | Evidence-grounded structured answer generation |
| `app/verification` | Claim-level evidence assessment and filtering |
| `app/services` | ChatService orchestration |
| `app/schemas` | Request, response, and domain schemas |
| `app/models` and `app/database` | SQLAlchemy models, engines, sessions, and transactions |

The frontend calls `POST /api/v1/chat`; the backend remains independently
configurable through environment variables. See the [API section](#api) and
the frontend's `VITE_API_BASE_URL` and `VITE_CHAT_TIMEOUT_MS` settings. The
frontend timeout defaults to 300 seconds so the sequential generation and
verification calls can each use their configured 120-second Ollama timeout.

## Database architecture

DHARA currently has two database paths:

- **SQLite:** The crawler and indexer persist crawl state, documents, chunks,
  and generated passage embeddings to the configured SQLite corpus. SQLite
  FTS5 and Python cosine retrieval remain available for this path.
- **PostgreSQL:** The app can create an application-scoped SQLAlchemy engine
  and session factory from `DATABASE_URL`. `DatabaseRuntime` passes that shared
  runtime into operations; each operation opens and closes its own SQLAlchemy
  session. PostgreSQL chat retrieval and source-metadata loading are integrated.

Crawler and indexer persistence remain SQLite-based. The explicit publisher
described below transfers their crawl state, extracted documents, PDF pages,
chunks, and validated embeddings into PostgreSQL; it does not change where
the crawler or indexer write.

### PostgreSQL migrations

Apply migrations from the repository root with `DATABASE_URL` set to the
intended PostgreSQL database:

```powershell
.\.venv\Scripts\alembic.exe -c backend\alembic.ini upgrade head
```

The migrations are:

| Revision | Changes |
| --- | --- |
| `0001_initial_pg` | Creates the PostgreSQL DHARA tables and enables the `vector` extension. |
| `0002_postgresql_lexical_search` | Adds `document_chunks.search_vector` as `tsvector`, populates it for existing rows, maintains it with a text-update trigger, and creates a GIN index. |
| `0003_pgvector_embedding_vector` | Adds nullable `document_chunks.embedding_vector` using `Vector(384)`. It preserves existing data and does not populate vectors. |

The migration's `search_vector` population is a lexical-search setup step; it
is separate from embedding backfill. `init_db()` is SQLite-only and must not be
used to create or alter the PostgreSQL schema.

## Retrieval

- **PostgreSQL lexical retrieval** searches the trigger-maintained
  `tsvector` using parameterized `plainto_tsquery('simple', ...)` and ranks
  matches with `ts_rank_cd`. The `simple` configuration tokenizes across
  scripts but is not a Hindi/Hinglish linguistic analyzer.
- **PostgreSQL vector retrieval** embeds the query with the configured E5
  embedder, then orders matching, non-null 384-dimensional vectors by pgvector
  cosine distance. It filters by the configured embedding model and dimension.
- **Hybrid retrieval** runs lexical and vector retrieval for the same query and
  combines their ranked results. By default each result list requests five
  candidates.
- **Reciprocal Rank Fusion (RRF)** adds `1 / (rrf_k + rank)` for each retriever
  in which a chunk appears. The default `rrf_k` is `60`. Duplicate chunk IDs
  within a retriever are discarded; overlapping results are fused by chunk ID
  and sorted by RRF score, best contributing rank, then chunk ID.
- Retrieved chunks retain source URL, canonical URL, title, section/page
  details, content hash, and fetch time. PostgreSQL lexical `ts_rank_cd` is
  kept distinct from the public BM25 score field.

If either half of PostgreSQL hybrid retrieval fails, the hybrid operation
raises an error rather than silently switching to SQLite.

## ChatService

`ChatService` accepts only `sqlite` and `postgresql` database runtimes; a
missing or unsupported runtime is rejected. For each request, it:

1. Runs hybrid retrieval with the bound runtime.
2. Loads source metadata using that same runtime.
3. Builds evidence and validates citation provenance against the configured
   host allowlist.
4. Generates a structured answer using the configured provider (Ollama by
   default).
5. Verifies claims against the prepared evidence, returning only accepted
   claims and their citations.

No evidence, invalid provenance, or insufficiently supported claims result in
abstention. Providers are closed after each request. The API does not expose
the unchecked generated draft.

## Local Ollama answer generation

The backend uses Ollama's local `/api/chat` endpoint through the existing
`httpx` dependency; it does not require an Ollama Python SDK. The adapter only
allows `http://localhost` or `http://127.0.0.1`, disables redirects and
environment proxies, requests JSON output, and maps connection, timeout,
missing-model, HTTP, and malformed-response failures to sanitized API errors.
There is no fallback answer when generation is unavailable.

Install Ollama for Windows from [ollama.com/download/windows](https://ollama.com/download/windows).
After installation, Ollama normally runs as a background application. In
PowerShell, verify it with:

```powershell
ollama --version
ollama list
```

No model is downloaded automatically. The configured default is
`qwen3.5:4b-q4_K_M`; Ollama lists this quantization at about 3.3 GB. The Qwen
3.5 family advertises support for 201 languages, but answer quality for
Hindi/Hinglish and evidence-following should still be evaluated locally. Check
available RAM/GPU before pulling it. To choose a different model, inspect the
[Ollama model library](https://ollama.com/library) and select a model that can
follow the JSON response format and supports the desired languages. After
choosing a model, pull it explicitly, for example:

```powershell
ollama pull qwen3.5:4b-q4_K_M
ollama run qwen3.5:4b-q4_K_M
```

Set these values in the ignored root `.env` (do not commit secrets):

```dotenv
LLM_OLLAMA_BASE_URL=http://127.0.0.1:11434
LLM_OLLAMA_MODEL=qwen3.5:4b-q4_K_M
LLM_OLLAMA_TIMEOUT_SECONDS=120
LLM_ANSWER_TEMPERATURE=0.1
LLM_ANSWER_TOP_P=0.9
```

`max_output_tokens` is set per chat request and bounded by the API schema.
Temperature and top-p apply to answer drafting; claim verification uses its
own deterministic settings. The model only receives the user query and
validated evidence excerpts. Its claim references are resolved by the backend
to retrieved evidence/citation IDs; the independent verifier decides which
claims can appear in the final response.

The adapter accepts loopback Ollama endpoints for a host-run API and
`host.docker.internal` for the Linux backend container to reach Ollama on the
Windows host. The container uses this host name through its Compose
configuration. For full chat retrieval, the configured multilingual E5 model
must also be present locally at `EMBEDDING_MODEL_PATH`; the retrieval path uses
Torch and Transformers and does not download model files at runtime.

### Windows native PostgreSQL driver note

On Windows systems where Application Control blocks Psycopg's bundled `libpq`
DLL, native Python startup may fail with `ImportError: no pq wrapper available`.
This is an operating-system code integrity restriction, not a DHARA database
configuration error. Use the Docker backend as the primary local runtime. Do not
disable Smart App Control, Defender, or Code Integrity to work around it. An
approved compatible driver installation or WSL2 can be evaluated separately.

### Containerized backend

Build and start the backend with the existing PostgreSQL service from the
repository root:

```powershell
docker compose --env-file .env -f infra\docker-compose.yml up --build -d backend
```

The backend waits for PostgreSQL's health check and connects to `postgres:5432`
on the existing Compose network. The container entrypoint rewrites only the
host and port of the existing `DATABASE_URL` in memory, preserving its escaped
credentials and query options without logging them. The existing
`dhara_postgres_data` volume and host port `5433` are preserved. The service
publishes the API on `127.0.0.1:8000`. Ollama is reached at
`host.docker.internal:11434`.

The image intentionally excludes `.env`, local environments, downloaded data,
and model assets. The embedding path inside the container defaults to
`/app/data/models/multilingual-e5-small`. Compose mounts the host directory
`data/models/multilingual-e5-small` there read-only, and fails container setup
if that host directory is absent. Obtain the model explicitly before starting
the backend; Docker image builds never download it. From the repository root,
run:

```powershell
New-Item -ItemType Directory -Force data\models\multilingual-e5-small | Out-Null
.\.venv\Scripts\python.exe -c "from huggingface_hub import snapshot_download; snapshot_download(repo_id='intfloat/multilingual-e5-small', local_dir='data/models/multilingual-e5-small')"
```

The API can start without model files only when the configured bind source is
present; vector retrieval and chat requests using hybrid retrieval fail
explicitly until the valid model assets are available. The missing-model error
identifies the configured path and points to these instructions.

With Python 3.11 and the backend requirements installed, start the API and
frontend in separate PowerShell windows. From the repository root:

```powershell
Set-Location C:\Users\nikhi\OneDrive\Desktop\DHARA-integration
python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

```powershell
Set-Location C:\Users\nikhi\OneDrive\Desktop\DHARA-integration\frontend
npm run dev
```

Set `VITE_API_BASE_URL=http://127.0.0.1:8000` for the frontend and configure
that exact frontend origin in `API_CORS_ORIGINS`. `VITE_CHAT_TIMEOUT_MS`
controls the browser request timeout and defaults to 300000 milliseconds. The
backend allows up to 120 seconds for each of its separate draft and verification
calls; increase the frontend timeout if local inference routinely needs more
time.

## Embedding vector backfill

`app.retrieval.vector_backfill` copies existing, valid E5 embeddings from
`document_chunks.embedding_json` into PostgreSQL's nullable
`embedding_vector` column. It does **not** generate embeddings, ingest documents,
or migrate the crawler/indexer. It requires an already-migrated PostgreSQL
schema with pgvector enabled and the legacy JSON embedding fields populated.
It is not run automatically at application startup.

Before running it, verify that `DHARA_BACKFILL_DATABASE_URL` selects the exact
intended PostgreSQL database. The utility checks that its target is PostgreSQL,
but does not independently confirm that the target is separate from the
application database. Do not point it at a production or application database
unless that is explicitly intended and approved.

Set `DHARA_BACKFILL_DATABASE_URL` through a secure local environment mechanism,
then run from the repository root:

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m app.retrieval.vector_backfill --batch-size 100
```

The utility validates model ID, dimension, numeric values, finiteness, and
normalization before writing. It processes bounded transactions (default batch
size: 100), updates only rows whose vector column is null, and preserves the
JSON source fields. Successfully populated rows are skipped on subsequent
runs, so interrupted runs can be resumed and rerunning does not overwrite
existing vectors. The output contains aggregate counts and skip reasons, not
document or vector contents. Invalid legacy embeddings are skipped, not
recomputed.

## SQLite-to-PostgreSQL publishing

The publishing service is an explicit, standalone operation. It is not run
during application startup and does not crawl or generate embeddings. First
run the SQLite indexer so that source chunks match the latest document content,
and ensure the PostgreSQL database has been migrated through `head`.

Set `DHARA_PUBLISH_DATABASE_URL` through a secure local environment mechanism
to the intended PostgreSQL target, then run from the backend directory:

```powershell
..\.venv\Scripts\python.exe -m app.ingestion.postgresql_publisher --sqlite-db-path data\crawl\dhara_crawl.db
```

The command requires the explicit PostgreSQL URL and rejects SQLite targets.
It prints aggregate insert/update counts and embedding skip reasons only; it
does not print connection URLs, document text, or vectors. The complete
PostgreSQL write is one transaction and rolls back on failure. Documents map
by `normalized_url`, never by SQLite document ID. Matching chunks reconcile by
the PostgreSQL document ID and `chunk_index`; target-only documents are left
untouched.

Valid embeddings must use the configured model ID and the 384-dimensional
normalized vector format accepted by retrieval. Missing or invalid embeddings
are preserved in their legacy metadata fields, are excluded from pgvector,
and appear in the aggregate skip counts. If source chunk hashes do not match
their document, publishing aborts; rerun the indexer before retrying.

The synthetic end-to-end PostgreSQL test creates a temporary SQLite source and
uses only the dedicated `DHARA_TEST_POSTGRES_URL` database. Configure that
variable securely to the isolated, migrated test database, then run from the
repository root:

```powershell
.\.venv\Scripts\python.exe -m pytest backend\tests\test_postgresql_publisher.py -q
```

Without that test URL, the PostgreSQL-specific test is skipped; the remaining
publisher tests use isolated temporary SQLite databases and run offline.

## Database environment variables

| Variable | Use |
| --- | --- |
| `DATABASE_URL` | Application database URL. Supports explicit SQLite or PostgreSQL for non-production app use; production requires PostgreSQL. Alembic migrations use this variable and require PostgreSQL. |
| `DHARA_TEST_POSTGRES_URL` | Dedicated PostgreSQL integration-test database only. Never use the application database. |
| `DHARA_BACKFILL_DATABASE_URL` | Explicitly selected PostgreSQL database for the standalone vector-backfill utility. Verify the target before invoking it. |
| `DHARA_PUBLISH_DATABASE_URL` | Explicitly selected PostgreSQL target for standalone SQLite-to-PostgreSQL publishing. Verify the target before invoking it. |

Do not commit environment files or put credentials in documentation, command
history, or test fixtures.

## Installation and local setup

Use the repository-root `.venv` with Python 3.11.9. If a local `.env` does not
exist, copy the example without overwriting an existing file:

```powershell
if (-not (Test-Path .env)) {
    Copy-Item .env.example .env
}
```

Install runtime and test dependencies from the repository root:

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\.venv\Scripts\python.exe -m pip install -r backend\requirements-dev.txt
```

For local PostgreSQL, the Compose file publishes port `5433` on loopback and
maps it to the container's PostgreSQL port. Configure the private
`DATABASE_URL` in `.env` to match that mapping. Start the database and apply
the migrations using the command in [PostgreSQL migrations](#postgresql-migrations).

The crawler and indexer use `CRAWLER_SQLITE_PATH` (default
`data/crawl/dhara_crawl.db`). The local E5 model path is
`EMBEDDING_MODEL_PATH` (default `data/models/multilingual-e5-small`); model
loading uses local files and does not download them. Chat generation requires
the configured Ollama service and model to be available.

Start the API from the repository root:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

## Testing

Run the backend suite from the repository root:

```powershell
.\.venv\Scripts\python.exe -m pytest backend\tests -q
```

The ordinary unit tests use offline fixtures and do not require live AU Bank
access, Ollama, or PostgreSQL. To enable PostgreSQL integration tests, set
`DHARA_TEST_POSTGRES_URL` in the test process environment to a dedicated
PostgreSQL test database before pytest collection. Never substitute
`DATABASE_URL`.

PostgreSQL integration coverage is in:

- `tests/test_postgresql_lexical.py` — migrations, PostgreSQL lexical and hybrid
  retrieval, and PostgreSQL ChatService integration.
- `tests/test_postgresql_vector_retrieval.py` — pgvector query and result
  integration.
- `tests/test_postgresql_vector_backfill.py` — backfill writes, batching,
  idempotency, and failure handling.
- `tests/test_postgresql_publisher.py` — source-to-target mapping, transactional
  reconciliation, and an opt-in synthetic PostgreSQL transfer.

These modules skip tests marked as PostgreSQL-required when
`DHARA_TEST_POSTGRES_URL` is unset. The lexical and vector-retrieval fixtures
require a PostgreSQL database name containing `test`, compare the target with
the configured application database, and upgrade the test database to the
current Alembic head. The backfill integration fixture requires the existing
`dhara_phase2c2_test` database with the DHARA tables and pgvector extension
already present; it does not run migrations. Test rows use synthetic markers
and are removed individually.

## API

`GET /health` returns `{"status":"ok"}` for process liveness only; it does not
check database or model readiness.

`POST /api/v1/chat` accepts an `AnswerRequest` with `query`,
`requested_language` (`auto`, `english`, `hindi`, or `hinglish`), and
`max_output_tokens`. It returns a `ChatResponse` with two top-level fields:

- `verification`: answer status, verified answer, accepted claims, citations,
  and verification audit details.
- `evidence`: evidence-bundle status, provenance-bearing evidence items,
  citations, and any abstention details.

The raw, unverified generation result is not returned as the answer. Request
validation failures use HTTP 422; raised database, retrieval, generation, or
verification availability errors use 503; orchestration contract failures use
502; unexpected failures use a sanitized 500 response. A verifier failure can
also be returned as a fail-closed `verification_failed` ChatResponse. Internal
exception text, request contents, and tracebacks are not returned in HTTP
error details.

Interactive API documentation is available at `/docs`; the OpenAPI document is
at `/openapi.json`.

## Security and limitations

- By default, the crawler restricts eligible URLs to its configured host
  allowlist and evaluates URL scope and `robots.txt` rules. Do not bypass
  robots directives, authentication, Cloudflare challenges, or other access
  controls. The `--no-fetch-robots` option is only appropriate when supplying
  a local robots file; do not use it to circumvent site policy. Access-denied
  and Cloudflare challenge responses are recorded as blocked; the crawler
  does not attempt to evade them.
- AU Bank crawling access has not yet been granted. This repository does not
  claim that actual AU Bank policy documents have been crawled, indexed, or
  validated.
- Test fixtures are synthetic engineering data, not real AU Bank pages,
  policies, rates, or other banking facts.
- Crawler and indexer persistence remains SQLite-based; a manual publishing
  command transfers their existing data into PostgreSQL.
- PostgreSQL `simple` lexical search is not a Hindi/Hinglish linguistic
  analyzer. Retrieval quality must be evaluated using an authorized corpus.
- Claim verification is model-assisted and does not guarantee semantic
  correctness or truth. Chat generation requires the configured local Ollama
  service/model; model availability or response quality is not guaranteed.
- CORS allows no browser origins by default. Configure exact client origins;
  wildcard origins are not supported.
