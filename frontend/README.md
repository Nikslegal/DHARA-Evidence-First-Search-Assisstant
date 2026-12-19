# DHARA frontend

React, TypeScript, and Vite client for the AU Bank conversational search assistant.

The frontend owns the conversation interface and communicates with the backend
through its configured API base URL. API access, page composition, and shared
types stay in separate folders:

| Folder | Responsibility |
| --- | --- |
| `public` | Static files served as-is |
| `src/assets` | Images and other bundled assets |
| `src/components` | Reusable interface pieces |
| `src/pages` | Screens |
| `src/hooks` | Reusable view logic |
| `src/services` | Backend API calls |
| `src/types` | Shared TypeScript types |
| `src/utils` | Small shared helpers |

The React application and Vite configuration are present. From this directory,
install the locked dependencies with `npm install`, then use `npm run dev` to
start the local frontend or `npm run build` to create a production bundle.
`npm test` runs the frontend's offline Node.js tests.

## Local setup

Use Node.js 20 or newer. From `frontend/`, install when you are ready to develop:

```powershell
npm install
```

Vite loads environment values from the repository root (see `envDir` in
`vite.config.ts`). Set `VITE_API_BASE_URL` there to the backend base URL; the
repository example uses `http://127.0.0.1:8000`. The backend must allow the
frontend's origin in `API_CORS_ORIGINS`. For the complete backend, database,
and frontend startup sequence, see the root [Quick start](../README.md#quick-start).

Chat responses depend on an available backend, a populated retrieval corpus,
the local E5 model files, and the configured Ollama model. With no relevant
verified evidence, DHARA should abstain.
