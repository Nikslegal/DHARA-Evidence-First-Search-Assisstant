import { useCallback, useEffect, useRef, useState } from "react";
import { requestAnswer } from "../services/chatApi";
import type { AnswerLanguage, CategoryId, CitationEvidence, Conversation, Language, Message, VerificationOutcome } from "../types/chat";

const CONVERSATIONS_KEY = "dhara.conversations.v1";
const LANGUAGE_KEY = "dhara.language.v1";
const ANSWER_LANGUAGE_KEY = "dhara.answer-language.v1";
const CATEGORIES: CategoryId[] = ["all", "accounts", "loans", "cards", "digital", "wealth", "help", "insights"];
const OUTCOMES: VerificationOutcome[] = ["verified", "partial", "abstained", "verification_failed"];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function safeUrl(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  try {
    const url = new URL(value);
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : undefined;
  } catch {
    return undefined;
  }
}

function readLanguage(): Language {
  try {
    const stored = sessionStorage.getItem(LANGUAGE_KEY);
    if (stored === "hi" || stored === "en") return stored;
  } catch { /* session storage can be blocked */ }
  return "en";
}

function readAnswerLanguage(): AnswerLanguage {
  try {
    const stored = sessionStorage.getItem(ANSWER_LANGUAGE_KEY);
    if (stored === "english" || stored === "hindi" || stored === "hinglish" || stored === "auto") return stored;
  } catch { /* session storage can be blocked */ }
  return "auto";
}

function sanitizeMessage(value: unknown): Message | null {
  if (!isRecord(value) || (value.role !== "user" && value.role !== "assistant")) return null;
  if (typeof value.id !== "string" || typeof value.text !== "string" || typeof value.createdAt !== "string") return null;
  if (value.role === "user") return { id: value.id, role: "user", text: value.text, createdAt: value.createdAt };

  // Discard legacy demo replies and old persisted assistant text without verifier status.
  if (!OUTCOMES.includes(value.outcome as VerificationOutcome)) return null;
  const outcome = value.outcome as VerificationOutcome;
  const citations: CitationEvidence[] = Array.isArray(value.citations)
    ? value.citations.flatMap((item): CitationEvidence[] => {
        if (!isRecord(item) || typeof item.citationId !== "string") return [];
        const url = safeUrl(item.url);
        if (!url) return [];
        const excerpts = Array.isArray(item.excerpts)
          ? item.excerpts.filter((excerpt): excerpt is string => typeof excerpt === "string")
          : [];
        return [{ citationId: item.citationId, title: typeof item.title === "string" ? item.title : url, url, excerpts }];
      })
    : [];
  return {
    id: value.id,
    role: "assistant",
    text: outcome === "verified" || outcome === "partial" ? value.text : "",
    createdAt: value.createdAt,
    outcome,
    citations,
  };
}

function readConversations(): Conversation[] {
  try {
    const raw = sessionStorage.getItem(CONVERSATIONS_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.flatMap((item) => {
      if (!isRecord(item) || typeof item.id !== "string" || typeof item.title !== "string") return [];
      if (typeof item.updatedAt !== "string" || !Array.isArray(item.messages)) return [];
      const messages = item.messages.flatMap((message) => {
        const sanitized = sanitizeMessage(message);
        return sanitized ? [sanitized] : [];
      });
      if (messages.length === 0) return [];
      const category = CATEGORIES.includes(item.category as CategoryId) ? item.category as CategoryId : "all";
      return [{ id: item.id, title: item.title, updatedAt: item.updatedAt, messages, category }];
    });
  } catch { return []; }
}

function titleFrom(text: string): string {
  const line = text.replace(/\s+/g, " ").trim();
  return line.length <= 48 ? line : `${line.slice(0, 47)}…`;
}

function createId(): string { return crypto.randomUUID(); }

export function useChat() {
  const [language, setLanguageState] = useState<Language>(readLanguage);
  const [answerLanguage, setAnswerLanguageState] = useState<AnswerLanguage>(readAnswerLanguage);
  const [conversations, setConversations] = useState<Conversation[]>(readConversations);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);
  const [category, setCategoryState] = useState<CategoryId>("all");
  const sendingRef = useRef(false);

  useEffect(() => {
    document.documentElement.lang = language === "hi" ? "hi" : "en";
    try { sessionStorage.setItem(LANGUAGE_KEY, language); } catch { /* ignore storage errors */ }
  }, [language]);

  useEffect(() => {
    try { sessionStorage.setItem(ANSWER_LANGUAGE_KEY, answerLanguage); } catch { /* ignore storage errors */ }
  }, [answerLanguage]);

  useEffect(() => {
    try { sessionStorage.setItem(CONVERSATIONS_KEY, JSON.stringify(conversations)); } catch { /* ignore storage errors */ }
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

  const sendMessage = useCallback(async (raw: string, selectedCategory: CategoryId = category) => {
    const text = raw.trim();
    if (!text || sendingRef.current) return;
    sendingRef.current = true;
    setApiError(null);
    const now = new Date().toISOString();
    const userMessage: Message = { id: createId(), role: "user", text, createdAt: now };
    const targetId = activeId ?? createId();
    setConversations((current) => current.some((conversation) => conversation.id === targetId)
      ? current.map((conversation) => conversation.id === targetId
        ? { ...conversation, updatedAt: now, category: selectedCategory, messages: [...conversation.messages, userMessage] }
        : conversation)
      : [{ id: targetId, title: titleFrom(text), updatedAt: now, messages: [userMessage], category: selectedCategory }, ...current]);
    setActiveId(targetId);
    setPendingId(targetId);

    try {
      const reply = await requestAnswer({ message: text, answerLanguage, conversationId: targetId, category: selectedCategory });
      const assistantMessage: Message = {
        id: createId(), role: "assistant", text: reply.text, createdAt: new Date().toISOString(),
        outcome: reply.outcome, citations: reply.citations,
      };
      setConversations((current) => current.map((conversation) => conversation.id === targetId
        ? { ...conversation, updatedAt: assistantMessage.createdAt, messages: [...conversation.messages, assistantMessage] }
        : conversation));
    } catch (error) {
      setApiError(error instanceof Error ? error.message : "Could not connect to the chat service.");
    } finally {
      sendingRef.current = false;
      setPendingId(null);
    }
  }, [activeId, answerLanguage, category]);

  const active = conversations.find((conversation) => conversation.id === activeId) ?? null;
  return {
    language, setLanguage, answerLanguage, setAnswerLanguage, category, setCategory, conversations, activeId,
    activeMessages: active?.messages ?? [], apiError, setApiError,
    sending: pendingId !== null && pendingId === activeId,
    busy: pendingId !== null, sendMessage, startNewConversation, selectConversation,
  };
}
