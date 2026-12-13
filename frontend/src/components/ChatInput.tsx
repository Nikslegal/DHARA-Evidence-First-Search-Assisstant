import { useEffect, useId, useRef, useState } from "react";
import type { FormEvent, KeyboardEvent } from "react";
import { copy } from "../content/copy";
import type { Language } from "../types/chat";
import { IconMic, IconSend } from "./Icons";
import styles from "./ChatInput.module.css";

interface SpeechResultList {
  readonly length: number;
  [index: number]: { readonly [index: number]: { transcript: string } };
}

interface SpeechRecognitionLike {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: ((event: { results: SpeechResultList }) => void) | null;
  onerror: (() => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}

function createRecognition(): SpeechRecognitionLike | null {
  const host = window as Window & {
    SpeechRecognition?: new () => SpeechRecognitionLike;
    webkitSpeechRecognition?: new () => SpeechRecognitionLike;
  };
  const Recognition = host.SpeechRecognition ?? host.webkitSpeechRecognition;
  if (!Recognition) return null;
  return new Recognition();
}

interface ChatInputProps {
  language: Language;
  disabled: boolean;
  focusSignal: number;
  onSend: (message: string) => void;
}

export function ChatInput({ language, disabled, focusSignal, onSend }: ChatInputProps) {
  const text = copy[language];
  const fieldId = useId();
  const statusId = useId();
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const [value, setValue] = useState("");
  const [listening, setListening] = useState(false);
  const [voiceNote, setVoiceNote] = useState<"unavailable" | "listening" | null>(null);

  useEffect(() => {
    inputRef.current?.focus();
  }, [focusSignal]);

  useEffect(() => {
    const field = inputRef.current;
    if (!field) return;
    field.style.height = "auto";
    field.style.height = `${Math.min(field.scrollHeight, 140)}px`;
  }, [value]);

  useEffect(() => {
    return () => {
      try {
        recognitionRef.current?.stop();
      } catch {
        /* already stopped */
      }
    };
  }, []);

  function submit() {
    const message = value.trim();
    if (!message || disabled) return;
    onSend(message);
    setValue("");
    setVoiceNote(null);
    try {
      recognitionRef.current?.stop();
    } catch {
      /* already stopped */
    }
    setListening(false);
  }

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    submit();
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      submit();
    }
  }

  function toggleVoice() {
    if (listening) {
      try {
        recognitionRef.current?.stop();
      } catch {
        /* already stopped */
      }
      setListening(false);
      setVoiceNote(null);
      return;
    }

    const recognition = createRecognition();
    if (!recognition) {
      setVoiceNote("unavailable");
      return;
    }

    recognition.lang = language === "hi" ? "hi-IN" : "en-IN";
    recognition.interimResults = false;
    recognition.continuous = false;
    recognition.onresult = (event) => {
      const transcript = event.results[0]?.[0]?.transcript?.trim();
      if (!transcript) return;
      setValue((current) => (current.trim() ? `${current.trim()} ${transcript}` : transcript));
    };
    recognition.onerror = () => {
      setListening(false);
      setVoiceNote("unavailable");
    };
    recognition.onend = () => setListening(false);
    recognitionRef.current = recognition;
    try {
      recognition.start();
      setListening(true);
      setVoiceNote("listening");
    } catch {
      setListening(false);
      setVoiceNote("unavailable");
    }
  }

  const status =
    voiceNote === "unavailable" ? text.voiceUnavailable : voiceNote === "listening" ? text.voiceListening : "";

  return (
    <form className={styles.composer} onSubmit={onSubmit}>
      <div className={styles.inner}>
        <div className={styles.row}>
          <label className="sr-only" htmlFor={fieldId}>
            {text.placeholder}
          </label>
          <div className={styles.field}>
            <textarea
              id={fieldId}
              ref={inputRef}
              className={styles.input}
              rows={1}
              value={value}
              placeholder={text.placeholder}
              disabled={disabled}
              aria-describedby={statusId}
              onChange={(event) => setValue(event.target.value)}
              onKeyDown={onKeyDown}
            />
          </div>
          <button
            type="button"
            className={styles.mic}
            aria-pressed={listening}
            aria-label={listening ? text.voiceStop : text.voiceStart}
            disabled={disabled}
            onClick={toggleVoice}
          >
            <IconMic className={styles.icon} />
          </button>
          <button type="submit" className={styles.send} aria-label={text.send} disabled={disabled || value.trim() === ""}>
            <span className={styles.sendLabel}>{text.send}</span>
            <IconSend className={styles.icon} />
          </button>
        </div>
        <p id={statusId} className={status ? styles.status : styles.hint} role="status">
          {status || text.composerHint}
        </p>
        <p className={styles.hint}>{text.disclaimer}</p>
      </div>
    </form>
  );
}
