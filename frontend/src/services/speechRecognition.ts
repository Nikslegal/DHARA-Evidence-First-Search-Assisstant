export interface SpeechRecognitionResultLike {
  readonly isFinal: boolean;
  readonly [index: number]: { readonly transcript: string };
}
export interface SpeechResultList {
  readonly length: number;
  [index: number]: SpeechRecognitionResultLike;
}

export interface SpeechRecognitionLike {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onstart: (() => void) | null;
  onresult: ((event: { results: SpeechResultList; resultIndex?: number }) => void) | null;
  onerror: ((event: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort?: () => void;
}

/** Tracks all result segments by index so interim updates replace themselves
 * and final segments are never lost or appended twice. */
export class SpeechTranscriptBuffer {
  private readonly finalSegments = new Map<number, string>();
  private readonly interimSegments = new Map<number, string>();

  update(event: { results: SpeechResultList; resultIndex?: number }): string {
    const firstChanged = Math.min(event.resultIndex ?? 0, event.results.length);
    for (let index = firstChanged; index < event.results.length; index += 1) {
      const result = event.results[index];
      const transcript = result?.[0]?.transcript?.trim() ?? "";
      if (!transcript) continue;
      if (result.isFinal) {
        this.finalSegments.set(index, transcript);
        this.interimSegments.delete(index);
      } else if (!this.finalSegments.has(index)) {
        this.interimSegments.set(index, transcript);
      }
    }
    return this.transcript;
  }

  get transcript(): string {
    const indexes = new Set([...this.finalSegments.keys(), ...this.interimSegments.keys()]);
    return [...indexes].sort((left, right) => left - right)
      .map((index) => this.finalSegments.get(index) ?? this.interimSegments.get(index) ?? "")
      .filter(Boolean)
      .join(" ");
  }
}

/** Browser Web Speech adapter. It uses one requested locale; mixed-language
 * recognition quality depends on the browser's remote/local speech engine. */
export function createBrowserSpeechRecognition(): SpeechRecognitionLike | null {
  if (typeof window === "undefined") return null;
  const host = window as Window & {
    SpeechRecognition?: new () => SpeechRecognitionLike;
    webkitSpeechRecognition?: new () => SpeechRecognitionLike;
  };
  const Recognition = host.SpeechRecognition ?? host.webkitSpeechRecognition;
  if (!Recognition) return null;
  try {
    return new Recognition();
  } catch {
    return null;
  }
}

export function resolveSpeechLocale(): string {
  // Native Web Speech accepts one locale per session; it does not expose
  // multilingual auto-detection. Use device locale, independent of UI language.
  return typeof navigator !== "undefined" && navigator.language.toLowerCase().startsWith("hi") ? "hi-IN" : "en-IN";
}
