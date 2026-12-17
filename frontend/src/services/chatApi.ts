import type { AssistantReply, ChatRequest, CitationEvidence } from "../types/chat";
import { toRequestedLanguage } from "./answerLanguage";

const CHAT_PATH = "/api/v1/chat";
const REQUEST_TIMEOUT_MS = 15000;

function apiBase(): string {
  const configured = import.meta.env.VITE_API_BASE_URL;
  return typeof configured === "string" && configured.trim()
    ? configured.trim().replace(/\/$/, "")
    : "http://127.0.0.1:8000";
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function stringField(value: unknown): string | undefined {
  return typeof value === "string" && value.trim() ? value.trim() : undefined;
}

function safeHttpUrl(value: unknown): string | undefined {
  const raw = stringField(value);
  if (!raw) return undefined;
  try {
    const url = new URL(raw);
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : undefined;
  } catch {
    return undefined;
  }
}

function safeAbstention(): AssistantReply {
  return { outcome: "abstained", text: "", citations: [] };
}

function mapResponse(data: unknown): AssistantReply {
  if (!isRecord(data) || !isRecord(data.verification) || !isRecord(data.evidence)) {
    throw new Error("The chat service returned an invalid response.");
  }

  const verification = data.verification;
  const answer = isRecord(verification.answer) ? verification.answer : null;
  const verificationStatus = verification.status;
  const answerStatus = answer?.status;

  if (verificationStatus === "verification_failed") {
    return { outcome: "verification_failed", text: "", citations: [] };
  }
  if (answerStatus === "abstained" || verificationStatus === "abstained") return safeAbstention();
  if ((verificationStatus !== "verified" && verificationStatus !== "partial") || answerStatus !== "answered") {
    return { outcome: "verification_failed", text: "", citations: [] };
  }

  const text = stringField(answer?.answer);
  if (!text || !Array.isArray(answer?.citations) || !Array.isArray(data.evidence.evidence)) {
    throw new Error("The chat service returned an incomplete verified response.");
  }

  const evidenceByCitation = new Map<string, string[]>();
  for (const item of data.evidence.evidence) {
    if (!isRecord(item) || !isRecord(item.citation)) continue;
    const citationId = stringField(item.citation.citation_id);
    const excerpt = stringField(item.text);
    if (!citationId || !excerpt) continue;
    evidenceByCitation.set(citationId, [...(evidenceByCitation.get(citationId) ?? []), excerpt]);
  }

  const citations: CitationEvidence[] = answer.citations.flatMap((value): CitationEvidence[] => {
    if (!isRecord(value)) return [];
    const citationId = stringField(value.citation_id);
    const url = safeHttpUrl(value.url);
    if (!citationId || !url) return [];
    const excerpts = evidenceByCitation.get(citationId) ?? [];
    return [{
      citationId,
      title: stringField(value.title),
      url,
      excerpts,
    }];
  });

  return {
    outcome: verificationStatus,
    text,
    citations,
  };
}

export async function requestAnswer(request: ChatRequest): Promise<AssistantReply> {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(`${apiBase()}${CHAT_PATH}`, {
      method: "POST",
      headers: { Accept: "application/json", "Content-Type": "application/json" },
      body: JSON.stringify({
        query: request.message,
        requested_language: toRequestedLanguage(request.answerLanguage),
        max_output_tokens: 512,
      }),
      signal: controller.signal,
    });
    if (!response.ok) throw new Error(`Chat service returned HTTP ${response.status}.`);
    if (!(response.headers.get("content-type") ?? "").includes("application/json")) {
      throw new Error("The chat service returned a non-JSON response.");
    }
    return mapResponse(await response.json());
  } catch (error) {
    if (error instanceof Error && error.name === "AbortError") {
      throw new Error("The chat service took too long to respond.");
    }
    throw error instanceof Error ? error : new Error("Could not connect to the chat service.");
  } finally {
    window.clearTimeout(timeout);
  }
}
