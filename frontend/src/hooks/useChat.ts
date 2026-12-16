import { useCallback, useEffect, useRef, useState } from "react";
import { ApiConfigurationError, ChatApiError, isUuid, requestAnswer } from "../services/chatApi";
import { copy } from "../content/copy";
import type { AssistantReply, CategoryId, ChatErrorCode, ChatRequest, Conversation, Language, Message } from "../types/chat";

const CONVERSATIONS_KEY = "dhara.conversations.v1";
const LANGUAGE_KEY = "dhara.language.v1";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

export function readLanguage(storage: Pick<Storage, "getItem"> = sessionStorage): Language {
  try {
    const stored = storage.getItem(LANGUAGE_KEY);
    if (stored === "hi" || stored === "en") return stored;
  } catch {
    /* session storage can be blocked */
  }
  return "en";
}

export function persistLanguage(language: Language, storage: Pick<Storage, "setItem"> = sessionStorage): void {
  try {
    storage.setItem(LANGUAGE_KEY, language);
  } catch {
    /* session storage can be blocked */
  }
}

export function sanitizeMessage(value: unknown, language: Language = readLanguage()): Message | null {
  if (!isRecord(value)) return null;
  if (value.role !== "user" && value.role !== "assistant") return null;
  if (typeof value.id !== "string" || typeof value.text !== "string") return null;
  if (typeof value.createdAt !== "string") return null;
  if (value.role === "user") {
    return { id: value.id, role: "user", text: value.text, createdAt: value.createdAt };
  }

  // Session storage is editable client state, not proof of backend verification.
  // Keep the turn in history but replace all saved assistant content with a safe notice.
  return {
    id: value.id,
    role: "assistant",
    text: "",
    createdAt: value.createdAt,
    state: "error",
    verification: "verification_failed",
    abstainTitle: copy[language].errorTitle,
    abstainBody: copy[language].errorBody,
    citations: [],
  };
}

export function readConversations(
  storage: Pick<Storage, "getItem"> = sessionStorage,
  language: Language = readLanguage(),
): Conversation[] {
  try {
    const raw = storage.getItem(CONVERSATIONS_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.flatMap((item) => {
      if (!isRecord(item) || typeof item.id !== "string" || typeof item.title !== "string") return [];
      if (typeof item.updatedAt !== "string" || !Array.isArray(item.messages)) return [];
      const messages = item.messages.flatMap((message) => {
        const sanitized = sanitizeMessage(message, language);
        return sanitized ? [sanitized] : [];
      });
      if (messages.length === 0) return [];
      const category = ["all", "accounts", "loans", "cards", "digital", "wealth", "help", "insights"].includes(String(item.category))
        ? (item.category as CategoryId)
        : "all";
      const backendConversationId = isUuid(item.backendConversationId)
        ? item.backendConversationId
        : undefined;
      return [{
        id: item.id,
        title: item.title,
        updatedAt: item.updatedAt,
        messages,
        category,
        ...(backendConversationId ? { backendConversationId } : {}),
      }];
    });
  } catch {
    return [];
  }
}

function titleFrom(text: string): string {
  const line = text.replace(/\s+/g, " ").trim();
  if (line.length <= 48) return line;
  return `${line.slice(0, 47)}…`;
}

function createId(): string {
  return crypto.randomUUID();
}

export function createTurnRequest(
  message: string,
  clientMessageId: string,
  conversation: Conversation | undefined,
  language: Language,
  category: CategoryId,
): ChatRequest {
  return {
    message,
    conversationId: conversation?.backendConversationId ?? null,
    clientMessageId,
    requestedLanguage: language === "hi" ? "hindi" : "english",
    category,
  };
}

function errorCopy(code: ChatErrorCode, language: Language): string {
  const text = copy[language];
  const messages: Record<ChatErrorCode, string> = {
    conversation_unavailable: text.errorConversationUnavailable,
    conversation_not_found: text.errorConversationNotFound,
    conflict: text.errorConflict,
    validation: text.errorValidation,
    verification: text.errorVerification,
    service_unavailable: text.errorServiceUnavailable,
    timeout: text.errorTimeout,
    network: text.errorNetwork,
    unexpected: text.errorUnexpected,
    invalid_response: text.errorUnexpected,
    configuration: text.errorUnexpected,
  };
  return messages[code];
}

function errorDetails(error: unknown, request: ChatRequest, language: Language) {
  const code: ChatErrorCode = error instanceof ApiConfigurationError
    ? "configuration"
    : error instanceof ChatApiError
      ? error.code
      : "network";
  const retryable = request.conversationId !== null &&
    error instanceof ChatApiError &&
    error.retryable;
  const body = request.conversationId === null
    ? `${errorCopy(code, language)} ${copy[language].errorFirstTurn}`
    : errorCopy(code, language);
  return { code, retryable, body };
}

export function useChat() {
  const [language, setLanguageState] = useState<Language>(() => readLanguage());
  const [conversations, setConversations] = useState<Conversation[]>(readConversations);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [category, setCategoryState] = useState<CategoryId>("all");
  const sendingRef = useRef(false);
  const retryRequestsRef = useRef(new Map<string, { request: ChatRequest; userMessageId: string }>());

  useEffect(() => {
    document.documentElement.lang = language === "hi" ? "hi" : "en";
    persistLanguage(language);
  }, [language]);

  useEffect(() => {
    try {
      sessionStorage.setItem(CONVERSATIONS_KEY, JSON.stringify(conversations));
    } catch {
      /* ignore quota or privacy errors */
    }
  }, [conversations]);

  const setLanguage = useCallback((next: Language) => {
    setLanguageState(next);
  }, []);

  const startNewConversation = useCallback((nextCategory?: CategoryId) => {
    setActiveId(null);
    if (nextCategory) setCategoryState(nextCategory);
  }, []);

  const setCategory = useCallback((next: CategoryId) => {
    setCategoryState(next);
    setConversations((current) => current.map((conversation) =>
      conversation.id === activeId ? { ...conversation, category: next } : conversation,
    ));
  }, [activeId]);

  const selectConversation = useCallback((id: string) => {
    const selected = conversations.find((conversation) => conversation.id === id);
    setActiveId(id);
    setCategoryState(selected?.category ?? "all");
  }, [conversations]);

  const executeRequest = useCallback(
    async (request: ChatRequest, targetId: string, userMessageId: string, existingReplyId?: string) => {
      const replyId = existingReplyId ?? createId();
      setPendingId(targetId);
      let reply: AssistantReply;
      let failure: ReturnType<typeof errorDetails> | undefined;
      try {
        reply = await requestAnswer(request);
      } catch (error) {
        failure = errorDetails(error, request, language);
        reply = {
          text: "",
          demo: false,
          state: "error",
          verification: "verification_failed",
          abstainTitle: copy[language].errorTitle,
          abstainBody: failure.body,
          citations: [],
        };
      }

      const assistantMessage: Message = {
        id: replyId,
        role: "assistant",
        text: reply.text,
        createdAt: new Date().toISOString(),
        demo: reply.demo,
        state: reply.state,
        verification: reply.verification,
        abstainTitle: reply.abstainTitle ?? (failure ? copy[language].errorTitle : undefined),
        abstainBody: reply.abstainBody ?? (failure ? failure.body : undefined),
        citations: reply.citations,
        errorCode: failure?.code,
        retryable: failure?.retryable,
      };

      setConversations((current) =>
        current.map((conversation) => {
          if (conversation.id !== targetId) return conversation;
          const existingIndex = conversation.messages.findIndex((message) => message.id === replyId);
          const messages = [...conversation.messages];
          if (existingIndex >= 0) messages[existingIndex] = assistantMessage;
          else messages.push(assistantMessage);
          return {
            ...conversation,
            updatedAt: assistantMessage.createdAt,
            backendConversationId: reply.conversationId ?? conversation.backendConversationId,
            messages,
          };
        }),
      );

      if (failure?.retryable) {
        retryRequestsRef.current.set(replyId, { request, userMessageId });
      } else {
        retryRequestsRef.current.delete(replyId);
      }
      sendingRef.current = false;
      setPendingId(null);
    },
    [language],
  );

  const sendMessage = useCallback(
    async (raw: string, selectedCategory: CategoryId = category) => {
      const text = raw.trim();
      if (!text || sendingRef.current) return;
      sendingRef.current = true;

      const now = new Date().toISOString();
      const userMessage: Message = {
        id: createId(),
        role: "user",
        text,
        createdAt: now,
      };
      const targetId = activeId ?? createId();
      const existingConversation = activeId === null
        ? undefined
        : conversations.find((conversation) => conversation.id === activeId);

      if (activeId !== null && !existingConversation?.backendConversationId) {
        const assistantMessage: Message = {
          id: createId(),
          role: "assistant",
          text: "",
          createdAt: new Date().toISOString(),
          state: "error",
          verification: "verification_failed",
          abstainTitle: copy[language].errorTitle,
          abstainBody: copy[language].errorConversationUnavailable,
          citations: [],
          errorCode: "conversation_unavailable",
        };
        setConversations((current) =>
          current.map((conversation) =>
            conversation.id === targetId
              ? { ...conversation, messages: [...conversation.messages, userMessage, assistantMessage] }
              : conversation,
          ),
        );
        sendingRef.current = false;
        return;
      }

      setConversations((current) => {
        if (current.some((conversation) => conversation.id === targetId)) {
          return current.map((conversation) =>
            conversation.id === targetId
              ? {
                  ...conversation,
                  updatedAt: now,
                  category: selectedCategory,
                  messages: [...conversation.messages, userMessage],
                }
              : conversation,
          );
        }
        return [
          {
            id: targetId,
            title: titleFrom(text),
            updatedAt: now,
            messages: [userMessage],
            category: selectedCategory,
          },
          ...current,
        ];
      });
      setActiveId(targetId);
      const request = createTurnRequest(text, userMessage.id, existingConversation, language, selectedCategory);
      await executeRequest(request, targetId, userMessage.id);
    },
    [activeId, category, conversations, executeRequest, language],
  );

  const retryMessage = useCallback(
    async (assistantMessageId: string) => {
      const retry = retryRequestsRef.current.get(assistantMessageId);
      if (!retry || sendingRef.current) return;
      const conversation = conversations.find((item) =>
        item.messages.some((message) => message.id === assistantMessageId),
      );
      if (!conversation) return;
      sendingRef.current = true;
      await executeRequest(retry.request, conversation.id, retry.userMessageId, assistantMessageId);
    },
    [conversations, executeRequest],
  );

  const active = conversations.find((conversation) => conversation.id === activeId) ?? null;

  return {
    language,
    setLanguage,
    category,
    setCategory,
    conversations,
    activeId,
    activeMessages: active?.messages ?? [],
    sending: pendingId !== null && pendingId === activeId,
    busy: pendingId !== null,
    sendMessage,
    retryMessage,
    startNewConversation,
    selectConversation,
  };
}
