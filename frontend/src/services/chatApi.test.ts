import { describe, expect, it } from "vitest";
import { chatApiUrl, mapChatResponse, requestedLanguage, serializeChatRequest } from "./chatApi";

const citation = {
  citation_id: "cite-1",
  document_id: 12,
  title: "Savings account information",
  url: "https://www.au.bank.in/personal-banking/savings-account",
  content_sha256: "a".repeat(64),
};

function answered(status: "verified" | "partial", answerText: string, citations: unknown = [citation]) {
  return {
    verification: {
      status,
      answer: { status: "answered", answer: answerText, citations },
      rejected_claims: [{ text: "Rejected draft must never be shown" }],
      unresolved_claims: [{ text: "Unresolved draft must never be shown" }],
    },
  };
}

describe("mapChatResponse", () => {
  it("accepts a verified answer only with valid backend citations", () => {
    const reply = mapChatResponse(answered("verified", "Verified answer"), "English question");
    expect(reply).toMatchObject({ state: "answer", verification: "verified", text: "Verified answer" });
    expect(reply.citations).toHaveLength(1);
    expect(reply.citations[0]).toMatchObject({ citationId: "cite-1", documentId: 12, title: "Savings account information" });
  });

  it("accepts the backend's partial answer content and accepted citations", () => {
    const reply = mapChatResponse(answered("partial", "Accepted claims only"), "English question");
    expect(reply).toMatchObject({ state: "answer", verification: "partial", text: "Accepted claims only" });
  });

  it.each(["", "   "]) ("rejects an empty answer (%j)", (answerText) => {
    expect(mapChatResponse(answered("verified", answerText), "question").state).toBe("error");
  });

  it("rejects an answered response with no valid citations", () => {
    expect(mapChatResponse(answered("verified", "No provenance", []), "question").state).toBe("error");
  });

  it("rejects a citation URL outside the backend's approved host defaults", () => {
    const reply = mapChatResponse(answered("verified", "Must not display", [{
      ...citation,
      url: "https://au.bank.in.example.invalid/forged",
    }]), "question");
    expect(reply.state).toBe("error");
    expect(reply.text).toBe("");
  });

  it("fails closed on unknown and inconsistent verification states", () => {
    expect(mapChatResponse({ verification: { status: "future_status", answer: { status: "answered", answer: "draft", citations: [citation] } } }, "question").state).toBe("error");
    expect(mapChatResponse({ verification: { status: "verified", answer: { status: "abstained", answer: "draft" } } }, "question").state).toBe("error");
  });

  it("uses the backend resolved query language for abstention, independently of UI language", () => {
    const reply = mapChatResponse({
      verification: {
        status: "abstained",
        answer: { status: "abstained", answer: "", response_language: "hindi", abstention_reason: "no_supported_claims" },
      },
    }, "What is the answer?");
    expect(reply.state).toBe("abstention");
    expect(reply.text).toMatch(/[\u0900-\u097f]/u);
  });

  it("keeps Hinglish distinct and requests backend auto detection for uncertain Latin text", () => {
    expect(requestedLanguage("नमस्ते, खाता कैसे खोलूँ?")).toBe("hindi");
    expect(requestedLanguage("mujhe savings account ke baare mein batao")).toBe("hinglish");
    expect(requestedLanguage("kal interest update")).toBe("auto");
  });
});

describe("serializeChatRequest", () => {
  it("sends the latest bounded history through the backend history schema", () => {
    const history = Array.from({ length: 8 }, (_, index) => ({
      role: "user" as const,
      content: `Question ${index}`,
    }));
    expect(serializeChatRequest({
      message: "What about those?",
      answerLanguage: "auto",
      conversationId: "local-only-id",
      category: "accounts",
      history,
    }, "english")).toEqual({
      query: "What about those?",
      requested_language: "english",
      max_output_tokens: 2048,
      history: history.slice(-6),
    });
  });
});

describe("chatApiUrl", () => {
  it("uses the same-origin API route when no build-time base URL is supplied", () => {
    expect(chatApiUrl("/api/v1/chat", undefined)).toBe("/api/v1/chat");
    expect(chatApiUrl("/api/v1/chat", "")).toBe("/api/v1/chat");
  });

  it("preserves an explicitly configured API base URL", () => {
    expect(chatApiUrl("/api/v1/chat", " http://127.0.0.1:8000/ "))
      .toBe("http://127.0.0.1:8000/api/v1/chat");
  });
});
