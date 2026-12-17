# DHARA admin API

All routes require `Authorization: Bearer <ADMIN_BEARER_TOKEN>`.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/admin/health` | API and storage connectivity |
| GET | `/api/admin/overview` | Aggregate dashboard state |
| GET | `/api/admin/crawl/stats` | Crawl queue and failure aggregates |
| GET | `/api/admin/index/stats` | Document, chunk, and embedding aggregates |
| GET | `/api/admin/refresh/history` | In-process refresh history |
| GET | `/api/admin/refresh/{job_id}` | One refresh job |
| POST | `/api/admin/refresh` | Start a local refresh job |

Example refresh body:

```json
{"mode":"resume","publish":false}
```

Example response status: `202 Accepted` with a job containing `job_id`, `status`,
`progress`, and stage-level aggregate data. Responses never include database URLs,
source text, secrets, or tracebacks.
