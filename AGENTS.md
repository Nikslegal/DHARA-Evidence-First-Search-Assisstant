# AGENTS.md — DHARA Coding & Engineering Guidelines

## Project Overview

**DHARA** is an Evidence-First Conversational Search Assistant for **AU Small Finance Bank** information.
Its core invariant is **evidence-first answering**: every banking fact, fee, rate, eligibility rule, or policy claim must be traceable to verified AU Bank source documents, or the system must abstain rather than guess.

## Architecture & Module Boundaries

- **Backend (`backend/app/`):** Python 3.11 + FastAPI, separated by responsibility:
  - `app/api`: HTTP endpoints and routing
  - `app/core`: Shared configuration (`pydantic-settings`) and logging
  - `app/crawler`: `robots.txt`, sitemap discovery, polite HTTP fetching, URL/hash tracking
  - `app/extraction`: HTML (`beautifulsoup4`) and PDF (`pymupdf`) parsing
  - `app/ingestion`: Text normalization, evidence-preserving chunking, deduplication, storage loading (and Celery tasks)
  - `app/retrieval`: Hybrid / vector search (`pgvector`)
  - `app/llm`: Language-model client interfaces
  - `app/verification`: Evidence checking and citation/grounding validation
  - `app/security`: Input validation, domain allowlisting, and data safeguards
  - `app/database`: SQLAlchemy engine, sessions, and DB utilities
  - `app/models`: Persistence models
  - `app/schemas`: Pydantic request/response and pipeline schemas
  - `app/services`: Use-case orchestration across modules
- **Frontend (`frontend/`):** Independent React + TypeScript + Vite client communicating only via `VITE_API_BASE_URL`.
- **Infrastructure (`infra/`, `database/`):** Local PostgreSQL (`pgvector/pgvector:pg16`) and Redis (`redis:7-alpine`) via Docker Compose.
- **Evaluation (`evaluation/`):** Offline evaluation datasets and run outputs (separate from runtime code).

Keep responsibilities strictly within their designated packages. Do not create duplicate crawler, ingestion, or utility directories.

## Python Environment & Dependencies

- **Python version:** 3.11.9
- **Virtual environment:** Use the existing repository-root `.venv` (`.\.venv\Scripts\python.exe`). Do **not** create a second virtual environment inside `backend/`.
- **Runtime dependencies:** `backend/requirements.txt` (do not remove existing entries).
- **Development/test dependencies:** `backend/requirements-dev.txt` (`pytest`, `respx`, etc.).
- **Configuration:** Copy `.env.example` to `.env` at the repository root for local runs. Never commit `.env`, credentials, or API keys.

## Coding Standards

1. **Type safety & schemas:** Use Python type annotations throughout. Use Pydantic models (`app/schemas`) for data boundaries and `pydantic-settings` (`app/core`) for environment configuration.
2. **Modularity:** Keep functions small, single-purpose, and cleanly separated between I/O (fetching/DB) and pure parsing/transformation logic so components are easy to unit test.
3. **No fabricated data:** Never hardcode or invent banking rates, fees, T&Cs, URL counts, or synthetic AU Bank facts in application code or prompts.
4. **Evidence preservation:** Retain provenance metadata (`source_url`, `canonical_url`, `title`, `section_heading`, `page_number` for PDFs, `content_hash`, `fetched_at`, `lastmod`) from crawl through extraction, chunking, storage, and retrieval.
5. **Polite & safe crawling:**
   - Strictly restrict crawling to explicitly allowlisted AU Bank domains.
   - Respect `robots.txt`, configure a clear `User-Agent`, enforce timeouts, retries with backoff, and rate limiting.
   - Use content hashes (`SHA-256`) and HTTP conditional headers (`ETag` / `Last-Modified`) to avoid redundant reprocessing.
6. **Data hygiene:** Never commit downloaded raw HTML/PDF documents, processed chunks, generated vector/search indexes, or local database files. Keep them in gitignored directories (`data/`, etc.).

## Testing & Verification

- Place all backend tests under `backend/tests/` mirroring `backend/app/` structure.
- Use `pytest` and `respx` to mock HTTP/sitemap/page fetches; **unit tests must run completely offline** without hitting live AU Bank endpoints or requiring running Docker services.
- Do not report tests or checks as passing unless executed after the final edit with all assertions passing.
