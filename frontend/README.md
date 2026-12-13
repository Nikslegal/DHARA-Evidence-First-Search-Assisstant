# DHARA frontend

React, TypeScript, and Vite client for the AU Bank conversational search assistant.

The frontend is independent of the backend. It will own the conversation interface. API access, page composition, and shared types stay in separate folders:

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

`package.json` declares React, TypeScript, Vite, and the `dev`, `build`, and `preview` scripts. Dependencies are not installed in this scaffold. UI source and the Vite config files are not added yet, so those scripts become usable once that shell exists.

## Local setup

Use Node.js 20 or newer. From `frontend/`, install when you are ready to develop:

```powershell
npm install
```

The API base URL placeholder is `VITE_API_BASE_URL` in the repository-root `.env.example`. Point the Vite environment directory at that file when the frontend config is added.
