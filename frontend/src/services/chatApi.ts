import type { AssistantReply, ChatRequest, Citation, CategoryId, FaqItem, Language } from "../types/chat";
import { demoFaqs } from "../content/faqs";
import {
  detectLanguage,
  toRequestedLanguage as detectedLanguageToRequest,
  type RequestedLanguage,
} from "../utils/detectLanguage";
import { toRequestedLanguage as configuredAnswerLanguage } from "./answerLanguage";
import { approvedAuBankSourceUrl } from "../utils/sourceUrl";

type ResolvedLanguage = "english" | "hindi" | "hinglish";
type ApiChatResponse = {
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
  evidence?: {
    evidence?: unknown;
  };
};

const apiBase = (import.meta.env.VITE_API_BASE_URL ?? "").trim().replace(/\/$/, "");
const configuredTimeout = Number(import.meta.env.VITE_CHAT_TIMEOUT_MS ?? 300000);
const requestTimeoutMs = Number.isFinite(configuredTimeout) && configuredTimeout >= 1000
  ? configuredTimeout
  : 300000;
const endpoint = "/api/v1/chat";

export interface FaqResponse { items: FaqItem[]; demo: boolean }

/** FAQ samples remain local until a backend FAQ contract is available. */
export async function requestFaqs(_language: Language, _category: CategoryId): Promise<FaqResponse> {
  return { items: demoFaqs, demo: true };
}

export class ApiConfigurationError extends Error {
  constructor(message = "The chat API endpoint is not configured.") {
    super(message);
    this.name = "ApiConfigurationError";
  }
}

export function requestedLanguage(query: string): RequestedLanguage {
  return detectedLanguageToRequest(detectLanguage(query));
}

/** Serialize only backend-supported chat fields, including bounded context turns. */
export function serializeChatRequest(request: ChatRequest, requested: RequestedLanguage) {
  return {
    query: request.message,
    requested_language: requested,
    max_output_tokens: 2048,
    ...(request.history?.length ? { history: request.history.slice(-6) } : {}),
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function evidenceExcerpts(value: unknown): Map<string, string[]> | null {
  if (value === undefined) return null;
  if (!Array.isArray(value)) return new Map();
  const excerpts = new Map<string, string[]>();
  for (const item of value) {
    if (!isRecord(item) || !isRecord(item.citation)) continue;
    const citationId = typeof item.citation.citation_id === "string" ? item.citation.citation_id.trim() : "";
    const excerpt = typeof item.text === "string" ? item.text.trim() : "";
    if (citationId && excerpt) excerpts.set(citationId, [...(excerpts.get(citationId) ?? []), excerpt]);
  }
  return excerpts;
}

function citationsFrom(value: unknown, excerpts: Map<string, string[]> | null): Citation[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((entry) => {
    if (!isRecord(entry)) return [];
    const citationId = typeof entry.citation_id === "string" ? entry.citation_id.trim() : "";
    const documentId = entry.document_id;
    const contentSha256 = typeof entry.content_sha256 === "string" ? entry.content_sha256.trim() : "";
    const url = typeof entry.url === "string" ? approvedAuBankSourceUrl(entry.url) : null;
    if (
      !citationId ||
      !Number.isInteger(documentId) ||
      !contentSha256 ||
      !url ||
      (excerpts !== null && !excerpts.has(citationId))
    ) return [];
    const title = typeof entry.title === "string" && entry.title.trim() ? entry.title.trim() : undefined;
    const citation = {
      citationId,
      documentId: documentId as number,
      contentSha256,
      title,
      url,
      verified: true,
      excerpts: excerpts?.get(citationId) ?? [],
    };
    return [citation as Citation];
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

function safeErrorReply(): AssistantReply {
  return {
    state: "error",
    verification: "verification_failed",
    outcome: "verification_failed",
    text: "",
    demo: false,
    citations: [],
  } as AssistantReply;
}

/** Validate backend output and expose only its verified, accepted answer content. */
export function mapChatResponse(
  payload: unknown,
  query: string,
  languageOverride?: RequestedLanguage,
): AssistantReply {
  if (!isRecord(payload)) return safeErrorReply();
  const result = payload as ApiChatResponse;
  const verification = result.verification;
  const answer = verification?.answer;
  if (!answer) return safeErrorReply();
  const excerpts = evidenceExcerpts(result.evidence?.evidence);

  if (
    (verification?.status === "verified" || verification?.status === "partial") &&
    answer.status === "answered" &&
    typeof answer.answer === "string" &&
    answer.answer.trim().length > 0
  ) {
    // The display marker is assigned only after the explicit verification state and
    // provenance-bearing citations have both been accepted.
    const citations = citationsFrom(answer.citations, excerpts);
    if (citations.length === 0) return safeErrorReply();
    const outcome = verification.status;
    return {
      state: "answer",
      verification: outcome,
      outcome,
      text: answer.answer,
      demo: false,
      citations,
    } as AssistantReply;
  }

  if (verification?.status === "abstained" && answer.status === "abstained") {
    const language = isResolvedLanguage(answer.response_language)
      ? answer.response_language
      : languageOverride ?? requestedLanguage(query);
    return {
      state: "abstention",
      verification: "abstained",
      outcome: "abstained",
      text: abstentionText(answer.abstention_reason, language),
      demo: false,
      abstained: true,
      citations: [],
    } as AssistantReply;
  }
  // verification_failed, unknown statuses, and inconsistent state pairs fail closed.
  return safeErrorReply();
}

/** Serialize only fields accepted by the backend chat request schema. */
export async function requestAnswer(request: ChatRequest, signal?: AbortSignal): Promise<AssistantReply> {
  if (!apiBase) throw new ApiConfigurationError();
  const timeoutSignal = AbortSignal.timeout(requestTimeoutMs);
  const requested = request.answerLanguage === "auto"
    ? requestedLanguage(request.message)
    : configuredAnswerLanguage(request.answerLanguage);
  const response = await fetch(`${apiBase}${endpoint}`, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify(serializeChatRequest(request, requested)),
    // Allow time for sequential generation and verification calls to local Ollama,
    // while retaining caller cancellation and a bounded timeout.
    signal: signal ? AbortSignal.any([signal, timeoutSignal]) : timeoutSignal,
  });
  if (!response.ok) throw new Error(`Chat API returned HTTP ${response.status}.`);
  if (!(response.headers.get("content-type") ?? "").includes("application/json")) {
    throw new Error("The chat service returned a non-JSON response.");
  }

  const payload: unknown = await response.json();
  if (!isRecord(payload) || !isRecord(payload.evidence) || !Array.isArray(payload.evidence.evidence)) {
    throw new Error("The chat service returned an invalid response.");
  }
  return mapChatResponse(payload, request.message, requested);
}
