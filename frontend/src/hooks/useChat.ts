import { useCallback, useEffect, useRef, useState } from "react";
import { requestAnswer } from "../services/chatApi";
import { copy } from "../content/copy";
import type { AnswerLanguage, AssistantReply, CategoryId, Conversation, Language, Message } from "../types/chat";

const CONVERSATIONS_KEY = "dhara.conversations.v1";
const LANGUAGE_KEY = "dhara.language.v1";
const ANSWER_LANGUAGE_KEY = "dhara.answer-language.v1";
const CATEGORIES: CategoryId[] = ["all", "accounts", "loans", "cards", "digital", "wealth", "help", "insights"];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function readLanguage(): Language {
  try {
    const stored = sessionStorage.getItem(LANGUAGE_KEY);
    if (stored === "hi" || stored === "en") return stored;
  } catch {
    /* session storage can be blocked */
  }
  return "en";
}

function readAnswerLanguage(): AnswerLanguage {
  try {
    const stored = sessionStorage.getItem(ANSWER_LANGUAGE_KEY);
    if (stored === "english" || stored === "hindi" || stored === "hinglish" || stored === "auto") return stored;
  } catch {
    /* session storage can be blocked */
  }
  return "auto";
}

export function sanitizeMessage(value: unknown, language: Language = readLanguage()): Message | null {
  if (!isRecord(value)) return null;
  if (value.role !== "user" && value.role !== "assistant") return null;
  if (typeof value.id !== "string" || typeof value.text !== "string" || typeof value.createdAt !== "string") return null;
  if (value.role === "user") return { id: value.id, role: "user", text: value.text, createdAt: value.createdAt };

  // Session storage is editable client state, not proof of backend verification.
  // Keep the turn but discard saved assistant content and verification metadata.
  return {
    id: value.id,
    role: "assistant",
    text: "",
    createdAt: value.createdAt,
    state: "error",
    verification: "verification_failed",
    outcome: "verification_failed",
    abstainTitle: copy[language].errorTitle,
    abstainBody: copy[language].errorBody,
    citations: [],
  };
}

export function conversationHistory(messages: Message[]): { role: "user" | "assistant"; content: string }[] {
  const eligible: { role: "user" | "assistant"; content: string }[] = [];
  for (const message of messages) {
    if (message.role === "user") {
      eligible.push({ role: "user", content: message.text });
      continue;
    }

    const isVerifiedAnswer = message.state === "answer"
      && (message.verification === "verified" || message.verification === "partial"
        || message.outcome === "verified" || message.outcome === "partial");
    if (isVerifiedAnswer) eligible.push({ role: "assistant", content: message.text });
  }
  return eligible.slice(-6);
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
      const category = CATEGORIES.includes(item.category as CategoryId) ? item.category as CategoryId : "all";
      return [{ id: item.id, title: item.title, updatedAt: item.updatedAt, messages, category }];
    });
  } catch {
    return [];
  }
}

function titleFrom(text: string): string {
  const line = text.replace(/\s+/g, " ").trim();
  return line.length <= 48 ? line : `${line.slice(0, 47)}…`;
}

function createId(): string {
  return crypto.randomUUID();
}

function verificationFields(reply: AssistantReply): Pick<Message, "state" | "verification" | "outcome"> {
  const result = reply as unknown as Record<string, unknown>;
  const outcome = result.outcome;
  const verification = result.verification ?? outcome;
  const state = result.state ?? (outcome === "verified" || outcome === "partial"
    ? "answer"
    : outcome === "abstained" ? "abstention" : "error");
  return {
    state: state as Message["state"],
    verification: verification as Message["verification"],
    outcome: outcome as Message["outcome"],
  };
}

export function useChat() {
  const [language, setLanguageState] = useState<Language>(readLanguage);
  const [answerLanguage, setAnswerLanguageState] = useState<AnswerLanguage>(readAnswerLanguage);
  const [conversations, setConversations] = useState<Conversation[]>(readConversations);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);
  const [category, setCategoryState] = useState<CategoryId>("all");
  const sendingRef = useRef(false);
  const requestControllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    document.documentElement.lang = language === "hi" ? "hi" : "en";
    try {
      sessionStorage.setItem(LANGUAGE_KEY, language);
    } catch {
      /* ignore quota or privacy errors */
    }
  }, [language]);

  useEffect(() => {
    try {
      sessionStorage.setItem(ANSWER_LANGUAGE_KEY, answerLanguage);
    } catch {
      /* ignore quota or privacy errors */
    }
  }, [answerLanguage]);

  useEffect(() => {
    try {
      sessionStorage.setItem(CONVERSATIONS_KEY, JSON.stringify(conversations));
    } catch {
      /* ignore quota or privacy errors */
    }
  }, [conversations]);

  const setLanguage = useCallback((next: Language) => setLanguageState(next), []);
  const setAnswerLanguage = useCallback((next: AnswerLanguage) => setAnswerLanguageState(next), []);
  const startNewConversation = useCallback((nextCategory?: CategoryId) => {
    setActiveId(null);
    setApiError(null);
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
    setApiError(null);
    setCategoryState(selected?.category ?? "all");
  }, [conversations]);

  const cancelRequest = useCallback(() => {
    requestControllerRef.current?.abort();
  }, []);

  const sendMessage = useCallback(async (
    raw: string,
    selectedCategory: CategoryId = category,
    retryExisting = false,
  ) => {
    const text = raw.trim();
    if (!text || sendingRef.current) return;
    const targetId = activeId ?? createId();
    const existingConversation = conversations.find((conversation) => conversation.id === targetId);
    if (retryExisting && !existingConversation) return;
    sendingRef.current = true;
    setApiError(null);

    const now = new Date().toISOString();
    if (retryExisting) {
      setConversations((current) => current.map((conversation) => {
        if (conversation.id !== targetId) return conversation;
        const messages = [...conversation.messages];
        const last = messages.at(-1);
        if (last?.role === "assistant" && last.state === "error") messages.pop();
        return { ...conversation, updatedAt: now, category: selectedCategory, messages };
      }));
    } else {
      const userMessage: Message = { id: createId(), role: "user", text, createdAt: now };
      setConversations((current) => current.some((conversation) => conversation.id === targetId)
        ? current.map((conversation) => conversation.id === targetId
          ? { ...conversation, updatedAt: now, category: selectedCategory, messages: [...conversation.messages, userMessage] }
          : conversation)
        : [{ id: targetId, title: titleFrom(text), updatedAt: now, messages: [userMessage], category: selectedCategory }, ...current]);
    }
    setActiveId(targetId);
    setPendingId(targetId);

    const requestController = new AbortController();
    requestControllerRef.current = requestController;
    let reply: AssistantReply;
    try {
      const historyMessages = [...(existingConversation?.messages ?? [])];
      if (retryExisting) {
        let currentQuestionIndex = -1;
        for (let index = historyMessages.length - 1; index >= 0; index -= 1) {
          if (historyMessages[index].role === "user") {
            currentQuestionIndex = index;
            break;
          }
        }
        if (currentQuestionIndex >= 0) historyMessages.splice(currentQuestionIndex, 1);
      }
      reply = await requestAnswer({
        message: text,
        answerLanguage,
        conversationId: targetId,
        category: selectedCategory,
        history: conversationHistory(historyMessages),
      }, requestController.signal);
    } catch (error) {
      if (requestController.signal.aborted) {
        sendingRef.current = false;
        requestControllerRef.current = null;
        setPendingId(null);
        return;
      }
      setApiError(error instanceof Error ? error.message : "Could not connect to the chat service.");
      reply = {
        text: "",
        state: "error",
        verification: "verification_failed",
        outcome: "verification_failed",
        demo: false,
        citations: [],
      } as AssistantReply;
    }

    const assistantMessage: Message = {
      id: createId(),
      role: "assistant",
      text: reply.text,
      createdAt: new Date().toISOString(),
      ...verificationFields(reply),
      demo: "demo" in reply ? reply.demo : false,
      abstainTitle: "abstainTitle" in reply ? reply.abstainTitle : undefined,
      abstainBody: "abstainBody" in reply ? reply.abstainBody : undefined,
      citations: reply.citations,
    };

    setConversations((current) => current.map((conversation) => conversation.id === targetId
      ? { ...conversation, updatedAt: assistantMessage.createdAt, messages: [...conversation.messages, assistantMessage] }
      : conversation));
    sendingRef.current = false;
    requestControllerRef.current = null;
    setPendingId(null);
  }, [activeId, answerLanguage, category, conversations]);

  const retryLastMessage = useCallback(() => {
    const conversation = conversations.find((item) => item.id === activeId);
    const lastUserMessage = conversation?.messages.slice().reverse().find((message) => message.role === "user");
    if (lastUserMessage) void sendMessage(lastUserMessage.text, conversation?.category ?? category, true);
  }, [activeId, category, conversations, sendMessage]);

  const active = conversations.find((conversation) => conversation.id === activeId) ?? null;
  return {
    language,
    setLanguage,
    answerLanguage,
    setAnswerLanguage,
    category,
    setCategory,
    conversations,
    activeId,
    activeMessages: active?.messages ?? [],
    apiError,
    setApiError,
    sending: pendingId !== null && pendingId === activeId,
    busy: pendingId !== null,
    sendMessage,
    retryLastMessage,
    cancelRequest,
    startNewConversation,
    selectConversation,
  };
}
