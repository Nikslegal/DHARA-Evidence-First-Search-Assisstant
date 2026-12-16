import { describe, expect, it } from "vitest";
import { createTurnRequest, persistLanguage, readConversations, readLanguage, sanitizeMessage } from "./useChat";
import { isDisplayableAnswer } from "../components/ChatMessage";

describe("persisted conversation safety", () => {
  it("keeps a legacy answer turn but removes its text and all stored verification claims", () => {
    const saved = {
      id: "assistant-1",
      role: "assistant",
      state: "answer",
      text: "Legacy unverified banking claim",
      createdAt: "2026-12-15T10:00:00.000Z",
    };
    const sanitized = sanitizeMessage(saved, "en");
    expect(sanitized).toMatchObject({ role: "assistant", state: "error", verification: "verification_failed", text: "", citations: [] });
    expect(isDisplayableAnswer(sanitized!)).toBe(false);
  });

  it("does not trust even explicitly verified status copied into session storage", () => {
    const saved = {
      id: "assistant-2",
      role: "assistant",
      state: "answer",
      verification: "verified",
      text: "Tampered saved answer",
      createdAt: "2026-12-15T10:00:00.000Z",
      citations: [{ citationId: "forged", documentId: 1, contentSha256: "a".repeat(64), url: "https://au.bank.in/", verified: true }],
    };
    expect(sanitizeMessage(saved, "en")?.text).toBe("");
  });

  it("returns an empty history for malformed serialized session data", () => {
    const storage = { getItem: () => "{not valid json" };
    expect(readConversations(storage, "en")).toEqual([]);
  });

  it("preserves valid user turns while discarding arbitrary assistant fields", () => {
    const storage = {
      getItem: () => JSON.stringify([{
        id: "conversation-1",
        title: "Question",
        updatedAt: "2026-12-15T10:00:00.000Z",
        category: "accounts",
        messages: [
          { id: "user-1", role: "user", text: "My question", createdAt: "2026-12-15T10:00:00.000Z" },
          { id: "assistant-1", role: "assistant", state: "answer", text: "untrusted", createdAt: "2026-12-15T10:00:01.000Z" },
        ],
      }]),
    };
    const [conversation] = readConversations(storage, "en");
    expect(conversation.messages[0].text).toBe("My question");
    expect(conversation.messages[1].text).toBe("");
    expect(conversation.messages[1].state).toBe("error");
  });
});

describe("multi-turn request state", () => {
  const serverConversationId = "8f9b9d1c-ecb3-4f4c-9a20-9b34d33e8a01";

  it("preserves only a valid backend conversation UUID during session restoration", () => {
    const storage = {
      getItem: () => JSON.stringify([
        {
          id: "local-1",
          title: "Question",
          updatedAt: "2026-12-15T10:00:00.000Z",
          backendConversationId: serverConversationId,
          messages: [{ id: "user-1", role: "user", text: "Question", createdAt: "2026-12-15T10:00:00.000Z" }],
        },
        {
          id: "local-2",
          title: "Invalid ID",
          updatedAt: "2026-12-15T10:00:00.000Z",
          backendConversationId: "not-a-uuid",
          messages: [{ id: "user-2", role: "user", text: "Question", createdAt: "2026-12-15T10:00:00.000Z" }],
        },
      ]),
    };

    const conversations = readConversations(storage, "en");
    expect(conversations).toHaveLength(2);
    expect(conversations[0].backendConversationId).toBe(serverConversationId);
    expect(conversations[1].backendConversationId).toBeUndefined();
  });

  it("uses the backend ID for follow-ups, no ID for a new chat, and explicit selector language", () => {
    const existing = {
      id: "local-1",
      title: "Question",
      updatedAt: "2026-12-15T10:00:00.000Z",
      messages: [],
      backendConversationId: serverConversationId,
    };

    expect(createTurnRequest("Follow up", "fca7f7de-fdc5-4db0-a1b1-efdf05071062", existing, "hi", "accounts"))
      .toMatchObject({
        conversationId: serverConversationId,
        clientMessageId: "fca7f7de-fdc5-4db0-a1b1-efdf05071062",
        requestedLanguage: "hindi",
      });
    expect(createTurnRequest("First question", "38a0b45a-4efb-49e3-9c2c-15cbe04c4e90", undefined, "en", "all"))
      .toMatchObject({ conversationId: null, requestedLanguage: "english" });
  });

  it("persists and restores the English/Hindi selector without resetting conversation state", () => {
    const values = new Map<string, string>();
    const storage = {
      getItem: (key: string) => values.get(key) ?? null,
      setItem: (key: string, value: string) => { values.set(key, value); },
    };

    persistLanguage("hi", storage);
    expect(readLanguage(storage)).toBe("hi");
    persistLanguage("en", storage);
    expect(readLanguage(storage)).toBe("en");
  });
});
