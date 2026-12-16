import { copy } from "../content/copy";
import type { Citation, Language, Message } from "../types/chat";
import { formatClock } from "../utils/format";
import { EvidenceCard } from "./EvidenceCard";
import { SafeAbstainMessage } from "./SafeAbstainMessage";
import { approvedAuBankSourceUrl } from "../utils/sourceUrl";
import styles from "./ChatMessage.module.css";

interface ChatMessageProps {
  message: Message;
  language: Language;
  onRetry?: (messageId: string) => void;
}

export function ChatMessage({ message, language, onRetry }: ChatMessageProps) {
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

  const displayableAnswer = isDisplayableAnswer(message);
  const displayableAbstention = message.state === "abstention" && message.verification === "abstained";
  const displayableError = !displayableAnswer && !displayableAbstention;
  const visibleCitations = displayableAnswer
    ? (message.citations ?? []).filter(isDisplayableCitation)
    : [];

  return (
    <article className={styles.assistant}>
      <div className={styles.meta}>
        <span className={styles.name} translate="no">
          DHARA
        </span>
        {message.demo ? <span className={styles.chip}>{text.sampleLabel}</span> : null}
        {displayableAnswer && message.verification === "verified" ? <span className={styles.chip}>{text.verifiedAnswer}</span> : null}
        {displayableAnswer && message.verification === "partial" ? <span className={styles.chip}>{text.partialAnswer}</span> : null}
      </div>
      {displayableAnswer ? (
        <p className={`${styles.bubble} ${styles.assistantBubble}`}>{message.text}</p>
      ) : displayableAbstention ? (
        <SafeAbstainMessage
          title={message.abstainTitle ?? ""}
          body={message.abstainBody ?? message.text}
        />
      ) : (
        <SafeAbstainMessage
          title={message.abstainTitle ?? text.errorTitle}
          body={message.abstainBody ?? text.errorBody}
        />
      )}
      {displayableError && message.retryable && onRetry ? (
        <button className={styles.retryButton} type="button" onClick={() => onRetry(message.id)}>
          {text.retry}
        </button>
      ) : null}
      {visibleCitations.map((citation, index) => <EvidenceCard key={`${citation.citationId}-${index}`} cardId={`${message.id}-${index}`} evidence={citation} language={language} />)}
      <time className={styles.time} dateTime={message.createdAt}>
        {time}
      </time>
    </article>
  );
}

export function isDisplayableAnswer(message: Message): boolean {
  if (
    message.role !== "assistant" ||
    message.state !== "answer" ||
    (message.verification !== "verified" && message.verification !== "partial") ||
    typeof message.text !== "string" ||
    !message.text.trim()
  ) return false;

  return Array.isArray(message.citations) && message.citations.some((citation) =>
    isDisplayableCitation(citation)
  );
}

function isDisplayableCitation(citation: Citation): boolean {
  return Boolean(citation) &&
    citation.verified === true &&
    typeof citation.citationId === "string" &&
    Boolean(citation.citationId.trim()) &&
    Number.isInteger(citation.documentId) &&
    typeof citation.contentSha256 === "string" &&
    Boolean(citation.contentSha256.trim()) &&
    typeof citation.url === "string" &&
    approvedAuBankSourceUrl(citation.url) !== null;
}
