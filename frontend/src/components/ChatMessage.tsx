import { copy } from "../content/copy";
import type { Language, Message } from "../types/chat";
import { formatClock } from "../utils/format";
import { EvidenceCard } from "./EvidenceCard";
import { SafeAbstainMessage } from "./SafeAbstainMessage";
import styles from "./ChatMessage.module.css";

interface ChatMessageProps {
  message: Message;
  language: Language;
}

export function ChatMessage({ message, language }: ChatMessageProps) {
  const text = copy[language];
  const time = formatClock(message.createdAt, language);

  if (message.role === "user") {
    return (
      <article className={styles.user}>
        <div className={styles.meta}>
          <span className={styles.name}>{text.you}</span>
        </div>
        <p className={`${styles.bubble} ${styles.userBubble}`}>{message.text}</p>
        <time className={styles.time} dateTime={message.createdAt}>
          {time}
        </time>
      </article>
    );
  }

  return (
    <article className={styles.assistant}>
      <div className={styles.meta}>
        <span className={styles.name} translate="no">
          DHARA
        </span>
        {message.demo ? <span className={styles.chip}>{text.sampleLabel}</span> : null}
      </div>
      {message.abstained ? (
        <SafeAbstainMessage title={message.abstainTitle ?? ""} body={message.abstainBody ?? message.text} />
      ) : (
        <p className={`${styles.bubble} ${styles.assistantBubble}`}>{message.text}</p>
      )}
      {message.evidence ? <EvidenceCard cardId={message.id} evidence={message.evidence} language={language} /> : null}
      <time className={styles.time} dateTime={message.createdAt}>
        {time}
      </time>
    </article>
  );
}
