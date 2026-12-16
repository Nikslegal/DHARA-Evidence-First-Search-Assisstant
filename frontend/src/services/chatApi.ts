import type { ChatRequest, Language, AssistantReply, Citation, CategoryId, FaqItem, ChatErrorCode } from "../types/chat";
import { demoFaqs } from "../content/faqs";
import { detectLanguage, toRequestedLanguage, type RequestedLanguage } from "../utils/detectLanguage";
import { approvedAuBankSourceUrl } from "../utils/sourceUrl";

type ResolvedLanguage = "english" | "hindi" | "hinglish";
type ApiChatResponse = {
  conversation_id?: unknown;
  verification?: {
    status?: unknown;
    answer?: {
      status?: unknown;
      answer?: unknown;
      response_language?: unknown;
      abstention_reason?: unknown;
      citations?: unknown;
    };
  };
};

const endpoint = "/api/v1/chat";

export interface FaqResponse { items: FaqItem[]; demo: boolean }

/** FAQ samples remain local until a backend FAQ contract is available. */
export async function requestFaqs(_language: Language, _category: CategoryId): Promise<FaqResponse> {
  return { items: demoFaqs, demo: true };
}

export class ApiConfigurationError extends Error {
  constructor(message = "The chat API endpoint is not configured.") { super(message); this.name = "ApiConfigurationError"; }
}

export class ChatApiError extends Error {
  constructor(
    readonly code: ChatErrorCode,
    readonly retryable: boolean,
    readonly status?: number,
  ) {
    super(code);
    this.name = "ChatApiError";
  }
}

export function requestedLanguage(query: string): RequestedLanguage {
  return toRequestedLanguage(detectLanguage(query));
}

export function isUuid(value: unknown): value is string {
  return typeof value === "string" &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/iu.test(value);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function citationsFrom(value: unknown): Citation[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((entry) => {
    if (!isRecord(entry)) return [];
    const citationId = typeof entry.citation_id === "string" ? entry.citation_id.trim() : "";
    const documentId = entry.document_id;
    const contentSha256 = typeof entry.content_sha256 === "string" ? entry.content_sha256.trim() : "";
    const url = typeof entry.url === "string" ? approvedAuBankSourceUrl(entry.url) : null;
    if (!citationId || !Number.isInteger(documentId) || !contentSha256 || !url) return [];
    const title = typeof entry.title === "string" && entry.title.trim() ? entry.title.trim() : undefined;
    return [{ citationId, documentId: documentId as number, contentSha256, title, url }];
  });
}

function isResolvedLanguage(value: unknown): value is ResolvedLanguage {
  return value === "english" || value === "hindi" || value === "hinglish";
}

function abstentionText(reason: unknown, language: RequestedLanguage | ResolvedLanguage): string {
  if (language === "hindi") {
    if (reason === "no_evidence" || reason === "no_supported_claims") return "इस प्रश्न का उत्तर देने के लिए AU Bank के सत्यापित स्रोतों में पर्याप्त जानकारी नहीं मिली।";
    if (reason === "verification_unavailable") return "उत्तर की सुरक्षा जाँच पूरी नहीं हो सकी, इसलिए मैं अभी उत्तर नहीं दे सकता।";
    return "उपलब्ध सत्यापित जानकारी के आधार पर इसका उत्तर देना संभव नहीं है।";
  }
  if (language === "hinglish") {
    if (reason === "no_evidence" || reason === "no_supported_claims") return "Verified AU Bank sources mein is sawal ka jawab dene ke liye kaafi jaankari nahi mili.";
    if (reason === "verification_unavailable") return "Answer ka safety check poora nahi ho saka, isliye main abhi jawab nahi de sakta.";
    return "Maujooda verified jaankari ke aadhar par main iska jawab nahi de sakta.";
  }
  if (reason === "no_evidence" || reason === "no_supported_claims") return "I couldn’t find enough information in verified AU Bank sources to answer this question.";
  if (reason === "verification_unavailable") return "I couldn’t complete the safety check for this answer, so I can’t provide it right now.";
  return "I can’t answer this from the verified information currently available.";
}

function safeErrorReply(conversationId?: string): AssistantReply {
  return {
    state: "error",
    verification: "verification_failed",
    text: "",
    demo: false,
    citations: [],
    conversationId,
  };
}

/** Validate backend output and expose only its verified, accepted answer content. */
export function mapChatResponse(payload: unknown, query: string, conversationId?: string): AssistantReply {
  if (!isRecord(payload)) return safeErrorReply(conversationId);
  const result = payload as ApiChatResponse;
  const responseConversationId = conversationId ?? (isUuid(result.conversation_id) ? result.conversation_id : undefined);
  if (!responseConversationId) return safeErrorReply();
  const verification = result.verification;
  const answer = verification?.answer;
  if (!answer) return safeErrorReply(responseConversationId);

  if (
    (verification?.status === "verified" || verification?.status === "partial") &&
    answer.status === "answered" &&
    typeof answer.answer === "string" &&
    answer.answer.trim().length > 0
  ) {
    // This marker is assigned only after the explicit verification state is accepted.
    const citations = citationsFrom(answer.citations).map((citation) => ({ ...citation, verified: true }));
    if (citations.length === 0) return safeErrorReply(responseConversationId);
    return {
      state: "answer",
      verification: verification.status,
      text: answer.answer,
      demo: false,
      citations,
      conversationId: responseConversationId,
    };
  }

  if (verification?.status === "abstained" && answer.status === "abstained") {
    const language = isResolvedLanguage(answer.response_language)
      ? answer.response_language
      : requestedLanguage(query);
    return {
      state: "abstention",
      verification: "abstained",
      text: abstentionText(answer.abstention_reason, language),
      demo: false,
      abstained: true,
      citations: [],
      conversationId: responseConversationId,
    };
  }
  // verification_failed, unknown statuses, and inconsistent state pairs fail closed.
  return safeErrorReply(responseConversationId);
}

/** Translate the frontend-only conversation state into the backend's strict request schema. */
export async function requestAnswer(request: ChatRequest): Promise<AssistantReply> {
  const apiBase = (import.meta.env.VITE_API_BASE_URL ?? "").trim().replace(/\/$/, "");
  if (!apiBase) throw new ApiConfigurationError();
  const body: Record<string, string | number> = {
    query: request.message,
    requested_language: request.requestedLanguage,
    max_output_tokens: 512,
    client_message_id: request.clientMessageId,
  };
  if (request.conversationId) body.conversation_id = request.conversationId;

  let response: Response;
  try {
    response = await fetch(`${apiBase}${endpoint}`, {
      method: "POST",
      headers: { Accept: "application/json", "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(30000),
    });
  } catch (error) {
    if (error instanceof Error && error.name === "TimeoutError") {
      throw new ChatApiError("timeout", true);
    }
    throw new ChatApiError("network", true);
  }

  if (!response.ok) {
    const mapped: Record<number, { code: ChatErrorCode; retryable: boolean }> = {
      404: { code: "conversation_not_found", retryable: false },
      409: { code: "conflict", retryable: true },
      422: { code: "validation", retryable: false },
      502: { code: "verification", retryable: true },
      503: { code: "service_unavailable", retryable: true },
    };
    const error = mapped[response.status] ?? { code: "unexpected" as const, retryable: response.status >= 500 };
    throw new ChatApiError(error.code, error.retryable, response.status);
  }

  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    throw new ChatApiError("invalid_response", false, response.status);
  }
  if (!isRecord(payload) || !isUuid(payload.conversation_id)) {
    throw new ChatApiError("invalid_response", false, response.status);
  }
  if (request.conversationId && payload.conversation_id !== request.conversationId) {
    throw new ChatApiError("invalid_response", false, response.status);
  }
  return mapChatResponse(payload, request.message, payload.conversation_id);
}
