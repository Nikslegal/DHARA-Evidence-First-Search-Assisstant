import { createDemoReply, serviceAbstain } from "../content/demoReplies";
import type { AssistantReply, CategoryId, ChatRequest, Evidence, FaqItem, Language } from "../types/chat";
import { demoFaqs } from "../content/faqs";

/**
 * Adapter for the future FastAPI chat endpoint.
 *
 * POST {VITE_API_BASE_URL}/api/chat
 * {
 *   "message": string,
 *   "language": "en" | "hi",
 *   "conversation_id": string,
 *   "category": "all" | "accounts" | "loans" | "cards" | "digital" | "wealth" | "help" | "insights"
 * }
 *
 * A reply is marked Source Verified only when this call returns
 * evidence.status "verified" with a title, an http(s) URL, an excerpt,
 * and a last_verified timestamp. Anything else is a labeled sample
 * or a safe abstention — never a hardcoded verification claim.
 */
const CHAT_PATH = "/api/chat";
const REQUEST_TIMEOUT_MS = 8000;

function apiBase(): string {
  const configured = import.meta.env.VITE_API_BASE_URL;
  if (typeof configured === "string" && configured.trim()) {
    return configured.trim().replace(/\/$/, "");
  }
  return "http://127.0.0.1:8000";
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function pickString(record: Record<string, unknown>, keys: string[]): string | null {
  for (const key of keys) {
    const value = record[key];
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return null;
}

function readVerifiedEvidence(value: unknown): Evidence | null {
  if (!isRecord(value) || value.status !== "verified") return null;
  const title = pickString(value, ["title"]);
  const excerpt = pickString(value, ["excerpt"]);
  const url = pickString(value, ["url"]);
  const lastVerified = pickString(value, ["last_verified", "lastVerified"]);
  if (!title || !excerpt || !url || !lastVerified) return null;
  if (!/^https?:\/\//i.test(url)) return null;
  const parsed = Date.parse(lastVerified);
  if (Number.isNaN(parsed)) return null;
  return {
    status: "verified",
    title,
    excerpt,
    url,
    lastVerified: new Date(parsed).toISOString(),
  };
}

function fromApiPayload(data: unknown, request: ChatRequest): AssistantReply | null {
  if (!isRecord(data) || data.demo === true) return null;
  const answer = pickString(data, ["answer", "message", "text"]) ?? "";
  const abstained = data.abstained === true;
  if (abstained) {
    const fallback = serviceAbstain(request.language);
    return {
      ...fallback,
      abstainBody: answer || fallback.abstainBody,
    };
  }
  const evidence = readVerifiedEvidence(data.evidence);
  if (!evidence || !answer) return serviceAbstain(request.language);
  return {
    text: answer,
    demo: false,
    abstained: false,
    evidence,
  };
}

async function requestFromApi(request: ChatRequest): Promise<AssistantReply> {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(`${apiBase()}${CHAT_PATH}`, {
      method: "POST",
      headers: { Accept: "application/json", "Content-Type": "application/json" },
      body: JSON.stringify({
        message: request.message,
        language: request.language,
        conversation_id: request.conversationId,
        category: request.category,
      }),
      signal: controller.signal,
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const contentType = response.headers.get("content-type") ?? "";
    if (!contentType.includes("application/json")) throw new Error("Expected JSON");
    const payload: unknown = await response.json();
    const parsed = fromApiPayload(payload, request);
    if (!parsed) throw new Error("Unusable payload");
    return parsed;
  } finally {
    window.clearTimeout(timeout);
  }
}

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => {
    window.setTimeout(resolve, ms);
  });
}

export async function requestAnswer(request: ChatRequest): Promise<AssistantReply> {
  try {
    return await requestFromApi(request);
  } catch {
    await wait(700);
    return createDemoReply(request.message, request.language);
  }
}

export interface FaqResponse {
  items: FaqItem[];
  demo: boolean;
}

const FAQ_CATEGORIES = new Set<CategoryId>([
  "accounts", "loans", "cards", "digital", "wealth", "help", "insights",
]);

/**
 * Future endpoint contract: GET /api/faqs?language=en&category=all returns
 * { "items": [{ "question": string, "category": CategoryId, "query_count": number }] }.
 * The endpoint must return anonymised aggregates. Counts are used only to rank
 * results and are never displayed to customers.
 */
export async function requestFaqs(language: Language, category: CategoryId): Promise<FaqResponse> {
  try {
    const params = new URLSearchParams({ language, category });
    const response = await fetch(`${apiBase()}/api/faqs?${params.toString()}`, {
      headers: { Accept: "application/json" },
      signal: AbortSignal.timeout(6000),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const payload: unknown = await response.json();
    if (!isRecord(payload) || !Array.isArray(payload.items)) throw new Error("Invalid FAQ payload");
    const items = payload.items.flatMap((item): FaqItem[] => {
      if (!isRecord(item) || typeof item.question !== "string" || !item.question.trim()) return [];
      if (typeof item.category !== "string" || !FAQ_CATEGORIES.has(item.category as CategoryId)) return [];
      const queryCount = item.query_count;
      if (typeof queryCount !== "number" || !Number.isFinite(queryCount) || queryCount <= 0) return [];
      return [{
        question: item.question.trim(),
        category: item.category as Exclude<CategoryId, "all">,
        queryCount,
      }];
    });
    items.sort((a, b) => (b.queryCount ?? 0) - (a.queryCount ?? 0));
    if (items.length === 0) return { items: demoFaqs, demo: true };
    return { items, demo: false };
  } catch {
    return { items: demoFaqs, demo: true };
  }
}
