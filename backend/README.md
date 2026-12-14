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

`requirements.txt` lists the backend runtime dependencies.

## Local setup

From the repository root, copy `.env.example` to `.env` and fill in the placeholders on your machine. Use the existing repository-root virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```

## Implementation status

The backend currently implements:

- Phase 1 document chunking and indexing.
- SQLite FTS5 lexical retrieval ranked with BM25.
- Local multilingual E5 passage and query embeddings, plus vector retrieval.
- Hybrid BM25 and vector retrieval using Reciprocal Rank Fusion.
- Evidence preparation and source citation provenance validation.
- An LLM provider abstraction and local Ollama HTTP adapter. Ollama inference has
  not been validated with an installed generation model.
- Evidence-grounded structured answer generation.
- Claim-level evidence verification and filtering. Verification is model-assisted
  and does not guarantee semantic correctness.

Step 8 API orchestration, including the FastAPI chat endpoint, is not implemented
yet. No live AU Bank corpus is claimed to be available or indexed.

PostgreSQL and Redis are defined in `infra/docker-compose.yml`; the current indexing
and retrieval implementation uses the configured SQLite database.

## Local multilingual embeddings

Passage indexing uses `intfloat/multilingual-e5-small` on CPU. Install the backend
requirements from the repository root, then explicitly download only the local model
files used by the backend (about 500 MB):

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\.venv\Scripts\hf.exe download intfloat/multilingual-e5-small config.json model.safetensors tokenizer.json tokenizer_config.json special_tokens_map.json sentencepiece.bpe.model --local-dir data\models\multilingual-e5-small
```

The model is stored under the gitignored `data/` directory. Runtime loading reads this
directory only and does not download model files. If it is absent or incomplete, the
indexer reports an actionable error. To build or refresh passage embeddings, run the
existing indexer after setup:

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m app.ingestion.indexer
```
