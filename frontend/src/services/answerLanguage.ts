import type { AnswerLanguage } from "../types/chat";

const BACKEND_LANGUAGES: readonly AnswerLanguage[] = ["auto", "english", "hindi", "hinglish"];

/** Validate and preserve the backend's answer-language enum without coupling it to UI locale. */
export function toRequestedLanguage(language: AnswerLanguage): AnswerLanguage {
  if (!BACKEND_LANGUAGES.includes(language)) throw new Error("Unsupported answer language.");
  return language;
}
