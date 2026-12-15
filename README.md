# DHARA

DHARA is a local-first conversational search assistant for AU Bank information. A person asks a question in ordinary language. The system is structured so that collecting sources, extracting content, storing it, searching it, drafting an answer, and checking that answer stay in separate modules.

This repository is the project skeleton: folders, dependency declarations, and local configuration. Application behavior is not implemented. Dependencies are not installed. No remote services are configured.

The backend and frontend are independent. They share configuration only through environment variables.

## Structure

```text
DHARA/
├── backend/          Python and FastAPI
│   ├── app/          api, core, crawler, extraction, ingestion,
│   │                 retrieval, llm, verification, security,
│   │                 database, models, schemas, services
│   ├── tests/
│   ├── requirements.txt
│   └── README.md
├── frontend/         React, TypeScript, and Vite
│   ├── public/
│   ├── src/          assets, components, pages, hooks,
│   │                 services, types, utils
│   ├── package.json
│   └── README.md
├── database/         init.sql
├── evaluation/       datasets and results
├── infra/            local Docker Compose services
├── docs/
├── .env.example
├── .gitignore
└── README.md
```

`docs/` is reserved for later design notes. `evaluation/datasets` holds future question sets. `evaluation/results` holds future run outputs.

## Local development

### Prerequisites

- Python 3.11 or newer
- Node.js 20 or newer
- Docker, for local PostgreSQL with pgvector and Redis

### Environment

Copy `.env.example` to `.env` at the repository root. Fill in `POSTGRES_PASSWORD` and replace `PASSWORD` inside `DATABASE_URL`. `.env` stays on this machine. `.gitignore` excludes it.

### PostgreSQL database

From the repository root, after `.env` exists:

```powershell
docker compose --env-file .env -f infra/docker-compose.yml up -d
```

Compose starts local PostgreSQL 16 with pgvector, a persistent named volume,
and a database health check. The PostgreSQL port is bound to loopback only.
After configuring `DATABASE_URL`, apply the initial PostgreSQL schema and
enable the vector extension with Alembic:

```powershell
.venv\Scripts\alembic.exe -c backend\alembic.ini upgrade head
```

The migration does not import or alter the existing SQLite database. Stop the
PostgreSQL service with:

```powershell
docker compose --env-file .env -f infra/docker-compose.yml down
```

### Backend

From `backend/`:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Leave the virtual environment uncreated until you are ready to develop. See `backend/README.md` for the package map.

### Frontend

From `frontend/`:

```powershell
npm install
```

`package.json` already declares the React, TypeScript, and Vite scripts (`dev`, `build`, `preview`). The UI source and Vite config are not in this skeleton yet. See `frontend/README.md`. The API base URL placeholder is `VITE_API_BASE_URL`.
