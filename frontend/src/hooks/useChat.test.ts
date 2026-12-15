import { describe, expect, it } from "vitest";
import { readConversations, sanitizeMessage } from "./useChat";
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
