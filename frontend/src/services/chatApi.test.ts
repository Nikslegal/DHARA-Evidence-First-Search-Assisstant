import { afterEach, describe, expect, it, vi } from "vitest";
import { ChatApiError, mapChatResponse, requestAnswer, requestedLanguage } from "./chatApi";

const serverConversationId = "8f9b9d1c-ecb3-4f4c-9a20-9b34d33e8a01";
const clientMessageId = "a39b89ce-48a5-4db4-b0cc-a615e36d5c71";

const citation = {
  citation_id: "cite-1",
  document_id: 12,
  title: "Savings account information",
  url: "https://www.au.bank.in/personal-banking/savings-account",
  content_sha256: "a".repeat(64),
};

function answered(status: "verified" | "partial", answerText: string, citations: unknown = [citation]) {
  return {
    conversation_id: serverConversationId,
    verification: {
      status,
      answer: { status: "answered", answer: answerText, citations },
      rejected_claims: [{ text: "Rejected draft must never be shown" }],
      unresolved_claims: [{ text: "Unresolved draft must never be shown" }],
    },
  };
}

function apiResponse(payload: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => payload,
  } as Response;
}

const newConversationRequest = {
  message: "What is the account fee?",
  conversationId: null,
  clientMessageId,
  requestedLanguage: "english",
  category: "accounts",
} as const;

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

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
      conversation_id: serverConversationId,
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

describe("requestAnswer", () => {
  it("sends a client message UUID and selected language, omitting a conversation ID for a new chat", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "https://api.example.test");
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(apiResponse(answered("verified", "Verified answer")));
    vi.stubGlobal("fetch", fetchMock);

    const reply = await requestAnswer(newConversationRequest);
    const options = fetchMock.mock.calls[0][1];
    const body = JSON.parse(String(options?.body)) as Record<string, unknown>;

    expect(fetchMock.mock.calls[0][0]).toBe("https://api.example.test/api/v1/chat");
    expect(body).toMatchObject({
      query: newConversationRequest.message,
      requested_language: "english",
      max_output_tokens: 512,
      client_message_id: clientMessageId,
    });
    expect(body).not.toHaveProperty("conversation_id");
    expect(reply.conversationId).toBe(serverConversationId);
  });

  it("sends a follow-up conversation ID and rejects a different returned ID", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "https://api.example.test");
    const followUp = { ...newConversationRequest, conversationId: serverConversationId };
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(apiResponse(answered("verified", "Follow-up")));
    vi.stubGlobal("fetch", fetchMock);
    await requestAnswer(followUp);
    const body = JSON.parse(String(fetchMock.mock.calls[0][1]?.body)) as Record<string, unknown>;
    expect(body.conversation_id).toBe(serverConversationId);

    fetchMock.mockResolvedValueOnce(apiResponse({
      ...answered("verified", "Wrong conversation"),
      conversation_id: "1d99b83c-379f-4241-9847-20f9d1d1d12f",
    }));
    await expect(requestAnswer(followUp)).rejects.toMatchObject({ code: "invalid_response" });
  });

  it.each([
    [404, "conversation_not_found"],
    [409, "conflict"],
    [422, "validation"],
    [502, "verification"],
    [503, "service_unavailable"],
  ] as const)("maps HTTP %i to a safe recovery code", async (status, code) => {
    vi.stubEnv("VITE_API_BASE_URL", "https://api.example.test");
    vi.stubGlobal("fetch", vi.fn<typeof fetch>().mockResolvedValue(apiResponse({}, status)));

    await expect(requestAnswer({ ...newConversationRequest, conversationId: serverConversationId }))
      .rejects.toMatchObject({ code, status });
  });

  it("classifies request timeouts and retains the same client ID for a retry", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "https://api.example.test");
    const timeout = Object.assign(new Error("timed out"), { name: "TimeoutError" });
    const fetchMock = vi.fn<typeof fetch>()
      .mockRejectedValueOnce(timeout)
      .mockResolvedValueOnce(apiResponse(answered("verified", "Recovered")));
    vi.stubGlobal("fetch", fetchMock);
    const followUp = { ...newConversationRequest, conversationId: serverConversationId };

    await expect(requestAnswer(followUp)).rejects.toBeInstanceOf(ChatApiError);
    await expect(requestAnswer(followUp)).resolves.toMatchObject({ conversationId: serverConversationId });

    const firstBody = JSON.parse(String(fetchMock.mock.calls[0][1]?.body)) as Record<string, unknown>;
    const secondBody = JSON.parse(String(fetchMock.mock.calls[1][1]?.body)) as Record<string, unknown>;
    expect(firstBody.client_message_id).toBe(clientMessageId);
    expect(secondBody.client_message_id).toBe(clientMessageId);
  });
});
