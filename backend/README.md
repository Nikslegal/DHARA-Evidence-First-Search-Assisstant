# DHARA backend

Python and FastAPI service for the AU Bank conversational search assistant.

The backend is independent of the frontend. It owns collection, extraction, storage, search, answering, and verification. Each area lives in its own package under `app/` so later work can grow without mixing responsibilities.

| Package | Responsibility |
| --- | --- |
| `app/api` | HTTP interface |
| `app/core` | Shared settings |
| `app/crawler` | Source collection |
| `app/extraction` | Page and document parsing |
| `app/ingestion` | Loading processed content into storage |
| `app/retrieval` | Search |
| `app/llm` | Language-model access |
| `app/verification` | Checking answers against sources |
| `app/security` | Request and data safeguards |
| `app/database` | Database access |
| `app/models` | Persistence models |
| `app/schemas` | Request and response shapes |
| `app/services` | Use-case coordination |

`requirements.txt` lists the initial dependencies. They are not installed in this scaffold.

## Local setup

From the repository root, copy `.env.example` to `.env` and fill in the placeholders on your machine. Then, from `backend/`:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Create the virtual environment when you start development. Keep it at `backend/.venv`. The root `.gitignore` excludes it.

PostgreSQL and Redis are defined in `infra/docker-compose.yml`. Start those before wiring the database or the task queue. Application modules are not implemented yet.
