# DHARA frontend

The existing React, TypeScript, and Vite application provides the DHARA chat UI, local conversation list, language selector, category controls, voice input, and evidence cards.

## Requirements and setup

- Node.js 20 or newer.
- From this directory, install dependencies once:

```powershell
npm install
```

Configure `VITE_API_BASE_URL` in the repository-root `.env` file. It must be the backend origin, without the `/api/v1/chat` path. For a local backend, for example:

```dotenv
VITE_API_BASE_URL=http://127.0.0.1:8000
```

The Vite configuration loads environment variables from the repository root. Do not commit `.env` files.

## Run and validate

From `frontend/`:

```powershell
npm run dev
npm test
npm run build
npm run preview
```

The frontend sends chat requests to `POST /api/v1/chat`. It uses the server-returned `conversation_id` for subsequent turns and a unique `client_message_id` for each user message. The English/Hindi selector is sent as the requested answer language; changing it does not start a new conversation.

Local conversation state, including backend conversation IDs, is stored in this browser tab's session storage. Conversation IDs are bearer capabilities: anyone who obtains one may be able to use it. The backend does not associate these IDs with authenticated user ownership. Saved assistant text is not trusted or restored as verified content; the server remains the source of follow-up context.

The UI only displays answers accepted as verified or partial and requires valid citations from approved AU Bank hosts. Abstentions, invalid responses, and request failures do not display unverified answer text.
