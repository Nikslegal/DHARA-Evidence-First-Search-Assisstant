import { useCallback, useEffect, useRef, useState } from "react";
import { requestAnswer } from "../services/chatApi";
import type { AssistantReply, CategoryId, Conversation, Evidence, Language, Message } from "../types/chat";

const CONVERSATIONS_KEY = "dhara.conversations.v1";
const LANGUAGE_KEY = "dhara.language.v1";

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

function sanitizeMessage(value: unknown): Message | null {
  if (!isRecord(value)) return null;
  if (value.role !== "user" && value.role !== "assistant") return null;
  if (typeof value.id !== "string" || typeof value.text !== "string") return null;
  if (typeof value.createdAt !== "string") return null;
  const message: Message = {
    id: value.id,
    role: value.role,
    text: value.text,
    createdAt: value.createdAt,
  };
  if (value.demo === true) message.demo = true;
  if (value.abstained === true) message.abstained = true;
  if (typeof value.abstainTitle === "string") message.abstainTitle = value.abstainTitle;
  if (typeof value.abstainBody === "string") message.abstainBody = value.abstainBody;
  if (isRecord(value.evidence) && (value.evidence.status === "sample" || value.evidence.status === "verified")) {
    const title = value.evidence.title;
    const excerpt = value.evidence.excerpt;
    if (typeof title === "string" && typeof excerpt === "string") {
      const evidence: Evidence = {
        status: value.evidence.status,
        title,
        excerpt,
        url: typeof value.evidence.url === "string" ? value.evidence.url : undefined,
        lastVerified: typeof value.evidence.lastVerified === "string" ? value.evidence.lastVerified : undefined,
      };
      const verified =
        evidence.status === "verified" &&
        Boolean(evidence.url && /^https?:\/\//i.test(evidence.url) && evidence.lastVerified);
      if (evidence.status === "sample" || verified) message.evidence = evidence;
    }
  }
  return message;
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
      const category = ["all", "accounts", "loans", "cards", "digital", "wealth", "help", "insights"].includes(String(item.category))
        ? (item.category as CategoryId)
        : "all";
      return [{ id: item.id, title: item.title, updatedAt: item.updatedAt, messages, category }];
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

export function useChat() {
  const [language, setLanguageState] = useState<Language>(readLanguage);
  const [conversations, setConversations] = useState<Conversation[]>(readConversations);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [category, setCategoryState] = useState<CategoryId>("all");
  const sendingRef = useRef(false);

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
      setPendingId(targetId);

      let reply: AssistantReply;
      try {
        reply = await requestAnswer({
          message: text,
          language,
          conversationId: targetId,
          category: selectedCategory,
        });
      } catch {
        reply = {
          text: "",
          demo: true,
          abstained: true,
          abstainTitle: language === "hi" ? "उत्तर अभी उपलब्ध नहीं है।" : "A reply isn't available right now.",
          abstainBody:
            language === "hi"
              ? "DHARA उत्तर सेवा तक नहीं पहुँच सकी। कोई सत्यापित उत्तर नहीं दिखाया जा रहा।"
              : "DHARA could not reach the answering service. No verified answer is shown.",
          evidence: null,
        };
      }

      const assistantMessage: Message = {
        id: createId(),
        role: "assistant",
        text: reply.text,
        createdAt: new Date().toISOString(),
        demo: reply.demo,
        abstained: reply.abstained,
        abstainTitle: reply.abstainTitle,
        abstainBody: reply.abstainBody,
        evidence: reply.evidence,
      };

      setConversations((current) =>
        current.map((conversation) =>
          conversation.id === targetId
            ? {
                ...conversation,
                updatedAt: assistantMessage.createdAt,
                messages: [...conversation.messages, assistantMessage],
              }
            : conversation,
        ),
      );
      sendingRef.current = false;
      setPendingId(null);
    },
    [activeId, category, language],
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
    startNewConversation,
    selectConversation,
  };
}
