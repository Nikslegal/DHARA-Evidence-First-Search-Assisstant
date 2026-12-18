import { useEffect, useId, useRef, useState } from "react";
import type { FormEvent, KeyboardEvent } from "react";
import { copy } from "../content/copy";
import type { Language } from "../types/chat";
import { createBrowserSpeechRecognition, resolveSpeechLocale, SpeechTranscriptBuffer, type SpeechRecognitionLike } from "../services/speechRecognition";
import { IconClose, IconMic, IconSend } from "./Icons";
import styles from "./ChatInput.module.css";

type VoiceState = "idle" | "starting" | "recording" | "processing" | "denied" | "noSpeech" | "error" | "unsupported" | "ready";

function abortRecognition(recognition: SpeechRecognitionLike | null) {
  if (!recognition) return;
  recognition.onstart = null;
  recognition.onresult = null;
  recognition.onerror = null;
  recognition.onend = null;
  try {
    if (recognition.abort) recognition.abort();
    else recognition.stop();
  } catch {
    /* already stopped */
  }
}

interface ChatInputProps {
  language: Language;
  disabled: boolean;
  focusSignal: number;
  onSend: (message: string) => void;
  onCancel: () => void;
}

export function ChatInput({ language, disabled, focusSignal, onSend, onCancel }: ChatInputProps) {
  const text = copy[language];
  const voiceText = text;
  const fieldId = useId();
  const statusId = useId();
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const [value, setValue] = useState("");
  const [voiceState, setVoiceState] = useState<VoiceState>("idle");
  const hasTranscriptRef = useRef(false);
  const stopRequestedRef = useRef(false);
  const draftBeforeRecordingRef = useRef("");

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
      abortRecognition(recognitionRef.current);
    };
  }, []);

  function submit() {
    const message = value.trim();
    if (!message || disabled) return;
    onSend(message);
    setValue("");
    abortRecognition(recognitionRef.current);
    setVoiceState("idle");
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
    if (voiceState === "recording") {
      stopRequestedRef.current = true;
      setVoiceState("processing");
      try {
        recognitionRef.current?.stop();
      } catch {
        /* already stopped */
      }
      return;
    }
    if (voiceState === "processing") return;

    const recognition = createBrowserSpeechRecognition();
    if (!recognition) {
      setVoiceState("unsupported");
      return;
    }

    hasTranscriptRef.current = false;
    stopRequestedRef.current = false;
    draftBeforeRecordingRef.current = value;
    const transcriptBuffer = new SpeechTranscriptBuffer();
    recognition.lang = resolveSpeechLocale();
    recognition.interimResults = true;
    recognition.continuous = true;
    recognition.onstart = () => setVoiceState("recording");
    recognition.onresult = (event) => {
      const transcript = transcriptBuffer.update(event);
      if (!transcript) return;
      const draft = draftBeforeRecordingRef.current;
      setValue(draft ? `${draft} ${transcript}` : transcript);
      hasTranscriptRef.current = true;
      if (stopRequestedRef.current) setVoiceState("processing");
    };
    recognition.onerror = (event) => {
      const error = event.error ?? "";
      setVoiceState(error === "not-allowed" || error === "service-not-allowed" ? "denied" : error === "no-speech" ? "noSpeech" : "error");
    };
    recognition.onend = () => setVoiceState((current) => {
      if (current === "denied" || current === "error" || current === "noSpeech" || current === "unsupported") return current;
      return hasTranscriptRef.current ? "ready" : stopRequestedRef.current ? "noSpeech" : "idle";
    });
    recognitionRef.current = recognition;
    setVoiceState("starting");
    try {
      recognition.start();
    } catch {
      setVoiceState("error");
    }
  }

  function cancelVoice() {
    abortRecognition(recognitionRef.current);
    setValue(draftBeforeRecordingRef.current);
    stopRequestedRef.current = true;
    setVoiceState("idle");
  }

  const voiceMessages: Record<VoiceState, string> = {
    idle: "",
    starting: voiceText.voiceStarting,
    recording: voiceText.voiceRecording,
    processing: voiceText.voiceProcessing,
    denied: voiceText.voicePermissionDenied,
    noSpeech: voiceText.voiceNoSpeech,
    error: voiceText.voiceError,
    unsupported: voiceText.voiceUnavailable,
    ready: voiceText.voiceTranscriptReady,
  };
  const status = voiceMessages[voiceState];
  const listening = voiceState === "starting" || voiceState === "recording" || voiceState === "processing";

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
            aria-pressed={voiceState === "recording" || voiceState === "starting"}
            aria-label={voiceState === "recording" ? text.voiceStop : text.voiceStart}
            disabled={disabled || voiceState === "starting" || voiceState === "processing"}
            onClick={toggleVoice}
          >
            <IconMic className={styles.icon} />
          </button>
          {listening ? (
            <button type="button" className={styles.voiceCancel} aria-label={text.voiceCancel} disabled={disabled} onClick={cancelVoice}>
              <IconClose className={styles.icon} />
            </button>
          ) : null}
          {disabled ? (
            <button type="button" className={styles.voiceCancel} aria-label={text.cancelRequest} onClick={onCancel}>
              <IconClose className={styles.icon} />
            </button>
          ) : null}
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
