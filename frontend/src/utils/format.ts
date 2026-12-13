import type { Language } from "../types/chat";

const localeFor = (language: Language) => (language === "hi" ? "hi-IN" : "en-IN");

export function formatClock(iso: string, language: Language): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat(localeFor(language), {
    hour: "numeric",
    minute: "2-digit",
  }).format(date);
}

export function formatStamp(iso: string, language: Language): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat(localeFor(language), {
    day: "numeric",
    month: "short",
    hour: "numeric",
    minute: "2-digit",
  }).format(date);
}
