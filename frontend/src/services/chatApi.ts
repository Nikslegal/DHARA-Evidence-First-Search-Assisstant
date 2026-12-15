import type { ChatRequest } from "../types/chat";
import type { CategoryId, FaqItem, Language } from "../types/chat";
import { demoFaqs } from "../content/faqs";

export interface FaqResponse { items: FaqItem[]; demo: boolean }

/** FAQ samples remain a local mock until their API contract is supplied. */
export async function requestFaqs(_language: Language, _category: CategoryId): Promise<FaqResponse> {
  return { items: demoFaqs, demo: true };
}

/** Raw transport only. The FastAPI response/request contract is intentionally not assumed here. */
export interface ChatTransport {
  send(request: ChatRequest, signal?: AbortSignal): Promise<unknown>;
}

const apiBase = (import.meta.env.VITE_API_BASE_URL ?? "").trim().replace(/\/$/, "");
const chatEndpoint = (import.meta.env.VITE_CHAT_ENDPOINT ?? "").trim();

export class ApiConfigurationError extends Error {
  constructor(message = "The chat API endpoint is not configured.") { super(message); this.name = "ApiConfigurationError"; }
}

/** Configure VITE_CHAT_ENDPOINT only after the backend contract is agreed. */
export const chatTransport: ChatTransport = {
  async send(request, signal) {
    if (!apiBase || !chatEndpoint) throw new ApiConfigurationError();
    const response = await fetch(`${apiBase}${chatEndpoint.startsWith("/") ? "" : "/"}${chatEndpoint}`, {
      method: "POST",
      headers: { Accept: "application/json", "Content-Type": "application/json" },
      // Payload mapping is deliberately a single, replaceable integration seam.
      body: JSON.stringify(request),
      signal,
    });
    if (!response.ok) throw new Error(`Chat API returned HTTP ${response.status}.`);
    return response.json() as Promise<unknown>;
  },
};

/** Deliberately requires the team to map the agreed API schema. */
export async function requestAnswer(request: ChatRequest): Promise<never> {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 15000);
  try {
    await chatTransport.send(request, controller.signal);
    throw new Error("Chat API response mapping is pending the backend contract.");
  } finally {
    window.clearTimeout(timeout);
  }
}
