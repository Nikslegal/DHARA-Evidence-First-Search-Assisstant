# DHARA admin setup

Configure the admin bearer secret only in the server environment. Add
`ADMIN_BEARER_TOKEN` to `.env` and choose a long random value. Never put it in
`VITE_*` variables or frontend source.

Recommended environment names:

- `ADMIN_BEARER_TOKEN`: required to read or change admin state.
- `REFRESH_INTERVAL_HOURS`: scheduler interface value; default `24`.
- `REFRESH_PUBLISH_ENABLED`: whether a refresh request may publish.
- `REFRESH_MAX_RETRIES`: bounded retry policy for a deployment worker.

`ADMIN_BEARER_TOKEN` is required for every `/api/admin/*` endpoint. Keep the
value in server environment configuration; do not add it to frontend source,
`VITE_*` variables, URLs, or logs.

Open `http://127.0.0.1:5173/#/admin` for the local dashboard. Enter the server
configured bearer token. The token is held only in React memory and is cleared
by logout or a page reload.

Admin routes return `503` when no server secret is configured, `401` for missing
or invalid bearer credentials, and `429` after repeated authentication failures.
