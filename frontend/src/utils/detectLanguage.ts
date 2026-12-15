import type { Language } from "../types/chat";

export type DetectedLanguage = Language | "hinglish";
export type RequestedLanguage = "auto" | "english" | "hindi" | "hinglish";

/** Lightweight script/phrase heuristic, not a substitute for backend NLP. */
export function detectLanguage(message: string): DetectedLanguage {
  if (/[\u0900-\u097f]/u.test(message)) return "hi";
  const romanHindi = /\b(kya|kaise|kaisa|hai|hain|tha|thi|chahiye|batao|bataiye|mujhe|mera|meri|mere|aap|mein|kahan|kab|kyun|kripya|kitna|kitne|lagenge|karna)\b/giu;
  const matches = message.match(romanHindi) ?? [];
  return matches.length > 0 ? "hinglish" : "en";
}

/** Preserve detected Hinglish; uncertain Latin text is delegated to backend auto detection. */
export function toRequestedLanguage(language: DetectedLanguage): RequestedLanguage {
  if (language === "hi") return "hindi";
  if (language === "hinglish") return "hinglish";
  return "auto";
}
