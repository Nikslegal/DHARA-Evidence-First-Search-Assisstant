import { useEffect, useId, useRef, useState } from "react";
import type { FormEvent, KeyboardEvent } from "react";
import { copy } from "../content/copy";
import type { AnswerLanguage, Language, SpeechLocale } from "../types/chat";
import {
  cancelRecognition,
  createBrowserSpeechRecognition,
  defaultSpeechLocale,
  mergeTranscript,
  SpeechTranscriptBuffer,
  speechErrorState,
  voiceStateAfterEnd,
  type SpeechRecognitionLike,
  type VoiceState,
} from "../services/speechRecognition";
import { IconClose, IconMic, IconSend } from "./Icons";
import styles from "./ChatInput.module.css";

interface ChatInputProps {
  language: Language;
  answerLanguage: AnswerLanguage;
  onAnswerLanguageChange: (language: AnswerLanguage) => void;
  disabled: boolean;
  focusSignal: number;
  onSend: (message: string) => void;
  onCancel: () => void;
}

export function ChatInput({
  language,
  answerLanguage,
  onAnswerLanguageChange,
  disabled,
  focusSignal,
  onSend,
  onCancel,
}: ChatInputProps) {
  const text = copy[language];
  const fieldId = useId();
  const statusId = useId();
  const answerLanguageId = useId();
  const speechLocaleId = useId();
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const originalDraftRef = useRef("");
  const hasTranscriptRef = useRef(false);
  const stopRequestedRef = useRef(false);
  const [value, setValue] = useState("");
  const [voiceState, setVoiceState] = useState<VoiceState>("idle");
  const [speechLocale, setSpeechLocale] = useState<SpeechLocale>(defaultSpeechLocale);
  const listening = voiceState === "starting" || voiceState === "recording" || voiceState === "processing";

  useEffect(() => {
    inputRef.current?.focus();
  }, [focusSignal]);

  useEffect(() => {
    const field = inputRef.current;
    if (!field) return;
    field.style.height = "auto";
    field.style.height = `${Math.min(field.scrollHeight, 140)}px`;
  }, [value]);

  useEffect(() => () => {
    cancelRecognition(recognitionRef.current, originalDraftRef.current);
    recognitionRef.current = null;
  }, []);

  function submit() {
    const message = value.trim();
    if (!message || disabled || listening) return;
    onSend(message);
    setValue("");
    cancelRecognition(recognitionRef.current, originalDraftRef.current);
    recognitionRef.current = null;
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
        setVoiceState(hasTranscriptRef.current ? "ready" : "noSpeech");
      }
      return;
    }
    if (listening) return;

    cancelRecognition(recognitionRef.current, originalDraftRef.current);
    recognitionRef.current = null;
    const recognition = createBrowserSpeechRecognition();
    if (!recognition) {
      setVoiceState("unsupported");
      return;
    }

    originalDraftRef.current = value;
    hasTranscriptRef.current = false;
    stopRequestedRef.current = false;
    const transcriptBuffer = new SpeechTranscriptBuffer();
    recognition.lang = speechLocale;
    recognition.interimResults = true;
    recognition.continuous = true;
    recognition.onstart = () => setVoiceState("recording");
    recognition.onresult = (event) => {
      const transcript = transcriptBuffer.update(event);
      setValue(mergeTranscript(originalDraftRef.current, transcript));
      hasTranscriptRef.current = transcript.length > 0;
      if (stopRequestedRef.current) setVoiceState("processing");
    };
    recognition.onerror = (event) => setVoiceState(speechErrorState(event.error));
    recognition.onend = () => setVoiceState((current) =>
      voiceStateAfterEnd(current, hasTranscriptRef.current, stopRequestedRef.current));
    recognitionRef.current = recognition;
    setVoiceState("starting");
    try {
      recognition.start();
    } catch {
      cancelRecognition(recognition, originalDraftRef.current);
      recognitionRef.current = null;
      setVoiceState("error");
    }
  }

  function cancelVoice() {
    setValue(cancelRecognition(recognitionRef.current, originalDraftRef.current));
    recognitionRef.current = null;
    stopRequestedRef.current = true;
    hasTranscriptRef.current = false;
    setVoiceState("idle");
  }

  const voiceMessages: Record<VoiceState, string> = {
    idle: "",
    starting: text.voiceStarting,
    recording: text.voiceRecording,
    processing: text.voiceProcessing,
    ready: text.voiceTranscriptReady,
    denied: text.voicePermissionDenied,
    noSpeech: text.voiceNoSpeech,
    error: text.voiceError,
    unsupported: text.voiceUnavailable,
  };
  const status = voiceMessages[voiceState];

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
          <button type="submit" className={styles.send} aria-label={text.send} disabled={disabled || listening || value.trim() === ""}>
            <span className={styles.sendLabel}>{text.send}</span>
            <IconSend className={styles.icon} />
          </button>
        </div>
        <div className={styles.preferences}>
          <label htmlFor={answerLanguageId}>{text.answerLanguage}</label>
          <select id={answerLanguageId} value={answerLanguage} disabled={disabled || listening}
            onChange={(event) => onAnswerLanguageChange(event.target.value as AnswerLanguage)}>
            <option value="auto">{text.answerAuto}</option>
            <option value="english">{text.english}</option>
            <option value="hindi">{text.hindi}</option>
            <option value="hinglish">{text.hinglish}</option>
          </select>
          <label htmlFor={speechLocaleId}>{text.speechLanguage}</label>
          <select id={speechLocaleId} value={speechLocale} disabled={disabled || listening}
            onChange={(event) => setSpeechLocale(event.target.value as SpeechLocale)}>
            <option value="en-IN">{text.speechEnglish}</option>
            <option value="hi-IN">{text.speechHindi}</option>
          </select>
        </div>
        <p id={statusId} className={status ? styles.status : styles.hint} role="status" aria-live="polite">
          {status || text.composerHint}
        </p>
        <p className={styles.hint}>{text.transcriptReview}</p>
        <p className={styles.hint}>{text.disclaimer}</p>
      </div>
    </form>
  );
}
