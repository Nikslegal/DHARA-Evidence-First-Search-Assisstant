import type { Language } from "../types/chat";

export type DetectedLanguage = Language | "hinglish";

/** Lightweight script/phrase heuristic, not a substitute for backend NLP. */
export function detectLanguage(message: string): DetectedLanguage {
  if (/[\u0900-\u097f]/u.test(message)) return "hi";
  const romanHindi = /\b(kya|kaise|kaisa|hai|hain|tha|thi|chahiye|batao|bataiye|mujhe|mera|meri|mere|aap|mein|kahan|kab|kyun|kripya|kitna|kitne|lagenge|karna)\b/giu;
  const matches = message.match(romanHindi) ?? [];
  return matches.length > 0 ? "hinglish" : "en";
}

/** The agreed frontend request schema currently supports only en/hi. Keep the
 * Hinglish transcript intact in `message`; backend can infer its mixed form. */
export function toRequestLanguage(language: DetectedLanguage): Language {
  return language === "en" ? "en" : "hi";
}
