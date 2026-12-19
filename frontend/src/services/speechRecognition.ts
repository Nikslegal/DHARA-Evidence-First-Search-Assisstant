export type VoiceState = "idle" | "starting" | "recording" | "processing" | "ready" | "denied" | "noSpeech" | "error" | "unsupported";
export type SpeechLocale = "en-IN" | "hi-IN";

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

/** Tracks indexed interim and final results so replacements never duplicate transcript text. */
export class SpeechTranscriptBuffer {
  private readonly finalSegments = new Map<number, string>();
  private readonly interimSegments = new Map<number, string>();

  update(event: { results: SpeechResultList; resultIndex?: number }): string {
    const firstChanged = Math.min(event.resultIndex ?? 0, event.results.length);
    for (let index = firstChanged; index < event.results.length; index += 1) {
      const result = event.results[index];
      const transcript = result?.[0]?.transcript?.trim() ?? "";
      if (result?.isFinal) {
        if (transcript) this.finalSegments.set(index, transcript);
        else this.finalSegments.delete(index);
        this.interimSegments.delete(index);
      } else if (transcript && !this.finalSegments.has(index)) {
        this.interimSegments.set(index, transcript);
      } else if (!transcript) {
        this.interimSegments.delete(index);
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

/** Browser Web Speech adapter; returns null when the browser does not expose it. */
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

/** Native speech recognition uses one locale per session, independent of UI language. */
export function defaultSpeechLocale(): SpeechLocale {
  return typeof navigator !== "undefined" && navigator.language.toLowerCase().startsWith("hi") ? "hi-IN" : "en-IN";
}

/** Kept for callers using the original device-locale helper. */
export function resolveSpeechLocale(): string {
  return defaultSpeechLocale();
}

export function speechErrorState(error: string | undefined): Extract<VoiceState, "denied" | "noSpeech" | "error"> {
  if (error === "not-allowed" || error === "service-not-allowed") return "denied";
  if (error === "no-speech") return "noSpeech";
  return "error";
}

export function voiceStateAfterEnd(
  previous: VoiceState,
  hasTranscript: boolean,
  stopRequested: boolean,
): VoiceState {
  if (previous === "denied" || previous === "error" || previous === "noSpeech" || previous === "unsupported") return previous;
  if (hasTranscript) return "ready";
  return stopRequested ? "noSpeech" : "idle";
}

export function mergeTranscript(draft: string, transcript: string): string {
  const recognized = transcript.trim();
  if (!recognized) return draft;
  const original = draft.trim();
  return original ? `${original} ${recognized}` : recognized;
}

/** Detaches callbacks before aborting, so an old session cannot update a new draft. */
export function cancelRecognition(recognition: SpeechRecognitionLike | null, originalDraft: string): string {
  if (!recognition) return originalDraft;
  recognition.onstart = null;
  recognition.onresult = null;
  recognition.onerror = null;
  recognition.onend = null;
  try {
    if (recognition.abort) recognition.abort();
    else recognition.stop();
  } catch {
    // Recognition may already have ended.
  }
  return originalDraft;
}
