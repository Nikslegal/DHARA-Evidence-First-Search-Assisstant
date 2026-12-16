import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const hookHarness = vi.hoisted(() => ({
  slots: [] as unknown[],
  cursor: 0,
  requestAnswer: vi.fn(),
}));

vi.mock("react", () => ({
  useState: (initial: unknown) => {
    const index = hookHarness.cursor++;
    if (!(index in hookHarness.slots)) {
      hookHarness.slots[index] = typeof initial === "function"
        ? (initial as () => unknown)()
        : initial;
    }
    return [
      hookHarness.slots[index],
      (next: unknown | ((current: unknown) => unknown)) => {
        hookHarness.slots[index] = typeof next === "function"
          ? (next as (current: unknown) => unknown)(hookHarness.slots[index])
          : next;
      },
    ];
  },
  useRef: (initial: unknown) => {
    const index = hookHarness.cursor++;
    if (!(index in hookHarness.slots)) hookHarness.slots[index] = { current: initial };
    return hookHarness.slots[index];
  },
  useEffect: (effect: () => unknown) => { void effect(); },
  useCallback: <T>(callback: T) => callback,
}));

vi.mock("../services/chatApi", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../services/chatApi")>();
  return { ...actual, requestAnswer: hookHarness.requestAnswer };
});

import { useChat } from "./useChat";
import { ChatApiError } from "../services/chatApi";
import type { AssistantReply, Conversation } from "../types/chat";

const serverConversationId = "8f9b9d1c-ecb3-4f4c-9a20-9b34d33e8a01";

function answer(conversationId: string): AssistantReply {
  return {
    state: "answer",
    verification: "verified",
    text: "Verified response",
    demo: false,
    citations: [],
    conversationId,
  };
}

function renderHook() {
  hookHarness.cursor = 0;
  return useChat();
}

function memoryStorage(initial: Record<string, string> = {}) {
  const values = new Map(Object.entries(initial));
  return {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, value); },
    values,
  };
}

beforeEach(() => {
  hookHarness.slots = [];
  hookHarness.cursor = 0;
  hookHarness.requestAnswer.mockReset();
  vi.stubGlobal("sessionStorage", memoryStorage());
  vi.stubGlobal("document", { documentElement: { lang: "" } });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("useChat multi-turn integration", () => {
  it("uses the returned server ID on follow-ups while retaining a separate local ID", async () => {
    hookHarness.requestAnswer
      .mockResolvedValueOnce(answer(serverConversationId))
      .mockResolvedValueOnce(answer(serverConversationId));

    await renderHook().sendMessage("First question");
    const afterFirst = renderHook();
    const localId = afterFirst.activeId;
    expect(localId).toBeTruthy();
    expect(afterFirst.conversations[0].id).toBe(localId);
    expect(afterFirst.conversations[0].backendConversationId).toBe(serverConversationId);

    await afterFirst.sendMessage("Follow-up question");
    expect(hookHarness.requestAnswer.mock.calls[0][0]).toMatchObject({
      conversationId: null,
      requestedLanguage: "english",
    });
    expect(hookHarness.requestAnswer.mock.calls[1][0]).toMatchObject({
      conversationId: serverConversationId,
      requestedLanguage: "english",
    });
    expect(hookHarness.requestAnswer.mock.calls[0][0].clientMessageId)
      .not.toBe(hookHarness.requestAnswer.mock.calls[1][0].clientMessageId);
  });

  it("starts a new backend conversation after New Chat and keeps selector language independent", async () => {
    hookHarness.requestAnswer
      .mockResolvedValueOnce(answer(serverConversationId))
      .mockResolvedValueOnce(answer(serverConversationId))
      .mockResolvedValueOnce(answer("316f6dbe-e7d6-4d58-b712-dc2a745ae230"));
    await renderHook().sendMessage("Existing chat");

    const existing = renderHook();
    existing.setLanguage("hi");
    const hindi = renderHook();
    await hindi.sendMessage("नई बातचीत");
    expect(hookHarness.requestAnswer.mock.calls[1][0]).toMatchObject({
      conversationId: serverConversationId,
      requestedLanguage: "hindi",
    });

    const beforeNewChat = renderHook();
    beforeNewChat.startNewConversation();
    const newChat = renderHook();
    expect(newChat.activeId).toBeNull();
    await newChat.sendMessage("First message in new chat");
    expect(hookHarness.requestAnswer.mock.calls[2][0].conversationId).toBeNull();
    expect(hookHarness.requestAnswer.mock.calls[2][0].requestedLanguage).toBe("hindi");
    expect(renderHook().conversations).toHaveLength(2);
  });

  it("restores a validated backend ID and sanitizes saved assistant content", async () => {
    const localConversation: Conversation = {
      id: "local-restored",
      title: "Restored question",
      updatedAt: "2026-12-15T10:00:00.000Z",
      backendConversationId: serverConversationId,
      messages: [
        { id: "user-restored", role: "user", text: "Earlier question", createdAt: "2026-12-15T10:00:00.000Z" },
        { id: "assistant-restored", role: "assistant", text: "Untrusted saved answer", createdAt: "2026-12-15T10:00:01.000Z", state: "answer", verification: "verified" },
      ],
    };
    vi.stubGlobal("sessionStorage", memoryStorage({
      "dhara.conversations.v1": JSON.stringify([localConversation]),
    }));
    hookHarness.requestAnswer.mockResolvedValueOnce(answer(serverConversationId));

    const restored = renderHook();
    restored.selectConversation("local-restored");
    const selected = renderHook();
    expect(selected.activeMessages[1].text).toBe("");
    await selected.sendMessage("Follow-up after restoration");
    expect(hookHarness.requestAnswer.mock.calls[0][0].conversationId).toBe(serverConversationId);
  });

  it("retries an established turn with the same IDs and replaces its error instead of duplicating messages", async () => {
    hookHarness.requestAnswer
      .mockResolvedValueOnce(answer(serverConversationId))
      .mockRejectedValueOnce(new ChatApiError("service_unavailable", true, 503))
      .mockResolvedValueOnce(answer(serverConversationId));

    await renderHook().sendMessage("First question");
    const established = renderHook();
    await established.sendMessage("Retry this turn");
    const failed = renderHook();
    const errorMessage = failed.activeMessages.at(-1)!;
    expect(errorMessage.retryable).toBe(true);

    await failed.retryMessage(errorMessage.id);
    const recovered = renderHook();
    expect(hookHarness.requestAnswer.mock.calls[1][0].clientMessageId)
      .toBe(hookHarness.requestAnswer.mock.calls[2][0].clientMessageId);
    expect(hookHarness.requestAnswer.mock.calls[1][0].conversationId)
      .toBe(hookHarness.requestAnswer.mock.calls[2][0].conversationId);
    expect(recovered.activeMessages).toHaveLength(4);
    expect(recovered.activeMessages.filter((message) => message.role === "user")).toHaveLength(2);
    expect(recovered.activeMessages.at(-1)).toMatchObject({ state: "answer", text: "Verified response" });
  });

  it("does not silently create a backend conversation after an unconfirmed first turn", async () => {
    hookHarness.requestAnswer
      .mockRejectedValueOnce(new ChatApiError("timeout", true))
      .mockResolvedValueOnce(answer(serverConversationId));

    await renderHook().sendMessage("Timed out first turn");
    const failed = renderHook();
    await failed.sendMessage("Another message in the same local chat");
    expect(hookHarness.requestAnswer).toHaveBeenCalledTimes(1);
    expect(renderHook().activeMessages.at(-1)?.errorCode).toBe("conversation_unavailable");

    renderHook().startNewConversation();
    await renderHook().sendMessage("Explicitly started new chat");
    expect(hookHarness.requestAnswer).toHaveBeenCalledTimes(2);
    expect(hookHarness.requestAnswer.mock.calls[1][0].conversationId).toBeNull();
  });
});
