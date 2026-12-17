import { copy } from "../content/copy";
import type { Language, Message } from "../types/chat";
import { formatClock } from "../utils/format";
import { EvidenceCard } from "./EvidenceCard";
import { SafeAbstainMessage } from "./SafeAbstainMessage";
import { VerificationBadge } from "./VerificationBadge";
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
        {message.outcome === "verified" ? <VerificationBadge tone="verified" label={text.claimsVerified} /> : null}
        {message.outcome === "partial" ? <VerificationBadge tone="partial" label={text.partiallyVerified} /> : null}
      </div>
      {message.outcome === "abstained" ? (
        <SafeAbstainMessage title={text.safelyAbstained} body={message.text || text.safeUnavailable} />
      ) : message.outcome === "verification_failed" ? (
        <SafeAbstainMessage title={text.verificationFailed} body={text.safeUnavailable} />
      ) : (
        <p className={`${styles.bubble} ${styles.assistantBubble}`}>{message.text}</p>
      )}
      {message.outcome === "verified" || message.outcome === "partial"
        ? message.citations?.map((citation) => <EvidenceCard key={citation.citationId} cardId={`${message.id}-${citation.citationId}`} citation={citation} language={language} />)
        : null}
      <time className={styles.time} dateTime={message.createdAt}>
        {time}
      </time>
    </article>
  );
}
