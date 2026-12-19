import { copy } from "../content/copy";
import type { ChatCitation, Language, Message } from "../types/chat";
import { formatClock } from "../utils/format";
import { approvedAuBankSourceUrl } from "../utils/sourceUrl";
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

  const displayableAnswer = isDisplayableAnswer(message) || isDisplayableOutcomeAnswer(message);
  const displayableAbstention = message.state === "abstention" && message.verification === "abstained"
    || message.outcome === "abstained";
  const visibleCitations = displayableAnswer
    ? (message.citations ?? []).filter(isDisplayableCitation)
    : [];
  const displayVerification = message.verification ?? message.outcome;
  const useOutcomeBadges = message.outcome !== undefined && message.verification === undefined;

  return (
    <article className={styles.assistant}>
      <div className={styles.meta}>
        <span className={styles.name} translate="no">
          DHARA
        </span>
        {message.demo ? <span className={styles.chip}>{text.sampleLabel}</span> : null}
        {displayableAnswer && !useOutcomeBadges && displayVerification === "verified"
          ? <span className={styles.chip}>{text.verifiedAnswer}</span>
          : null}
        {displayableAnswer && !useOutcomeBadges && displayVerification === "partial"
          ? <span className={styles.chip}>{text.partialAnswer}</span>
          : null}
        {displayableAnswer && message.outcome === "verified"
          ? <VerificationBadge tone="verified" label={text.claimsVerified} />
          : null}
        {displayableAnswer && message.outcome === "partial"
          ? <VerificationBadge tone="partial" label={text.partiallyVerified} />
          : null}
      </div>
      {displayableAnswer ? (
        <p className={`${styles.bubble} ${styles.assistantBubble}`}>{message.text}</p>
      ) : displayableAbstention ? (
        <SafeAbstainMessage
          title={message.abstainTitle ?? text.safelyAbstained}
          body={message.abstainBody ?? (message.text || text.safeUnavailable)}
        />
      ) : (
        <SafeAbstainMessage title={text.errorTitle} body={text.errorBody} />
      )}
      {visibleCitations.map((citation, index) => {
        // Both names are supplied during the branch component merge; either card
        // implementation receives the fields it consumes.
        const cardProps = {
          cardId: `${message.id}-${index}`,
          evidence: citation,
          citation,
          language,
        } as Parameters<typeof EvidenceCard>[0];
        return <EvidenceCard key={`${citation.citationId}-${index}`} {...cardProps} />;
      })}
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

  return Array.isArray(message.citations) && message.citations.some(isDisplayableCitation);
}

function isDisplayableOutcomeAnswer(message: Message): boolean {
  if (
    message.role !== "assistant" ||
    (message.outcome !== "verified" && message.outcome !== "partial") ||
    (message.state !== undefined && message.state !== "answer") ||
    (message.verification !== undefined && message.verification !== message.outcome) ||
    typeof message.text !== "string" ||
    !message.text.trim()
  ) return false;

  return Array.isArray(message.citations) && message.citations.some(isDisplayableCitation);
}

function isDisplayableCitation(citation: ChatCitation): boolean {
  return Boolean(citation) &&
    citation.verified === true &&
    typeof citation.citationId === "string" &&
    Boolean(citation.citationId.trim()) &&
    Number.isInteger(citation.documentId) &&
    typeof citation.contentSha256 === "string" &&
    Boolean(citation.contentSha256.trim()) &&
    typeof citation.url === "string" &&
    approvedAuBankSourceUrl(citation.url) !== null &&
    Array.isArray(citation.excerpts) &&
    citation.excerpts.every((excerpt) => typeof excerpt === "string");
}
