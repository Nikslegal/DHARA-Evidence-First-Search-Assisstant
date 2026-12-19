import { useState } from "react";
import { copy } from "../content/copy";
import type { Citation, CitationEvidence, Language } from "../types/chat";
import { approvedAuBankSourceUrl } from "../utils/sourceUrl";
import { VerificationBadge } from "./VerificationBadge";
import styles from "./EvidenceCard.module.css";

type EvidenceCardProps = {
  cardId: string;
  language: Language;
  defaultOpen?: boolean;
} & (
  | { evidence: Citation; citation?: CitationEvidence }
  | { citation: CitationEvidence; evidence?: Citation }
);

export function EvidenceCard({ cardId, evidence, citation, language, defaultOpen = true }: EvidenceCardProps) {
  const text = copy[language];
  const [open, setOpen] = useState(defaultOpen);
  const panelId = `evidence-${cardId}`;
  const citationId = evidence?.citationId ?? citation?.citationId ?? "";
  const title = evidence?.title ?? citation?.title;
  const safeUrl = approvedAuBankSourceUrl(evidence?.url ?? citation?.url ?? "");
  const excerpts = citation?.excerpts ?? [];
  const hasProvenance = evidence !== undefined &&
    Number.isInteger(evidence.documentId) &&
    typeof evidence.contentSha256 === "string" &&
    Boolean(evidence.contentSha256.trim());
  const verified = evidence?.verified === true && hasProvenance && safeUrl !== null;

  return (
    <section className={styles.card} aria-label={text.evidenceLabel}>
      <div className={styles.top}>
        <VerificationBadge
          tone={verified ? "verified" : "neutral"}
          label={verified ? text.sourceVerified : safeUrl ? text.samplePreview : text.sourceUnavailable}
        />
        <span className={styles.context}>{text.citationContext}</span>
        <button
          type="button"
          className={styles.toggle}
          aria-expanded={open}
          aria-controls={panelId}
          onClick={() => setOpen((current) => !current)}
        >
          {open ? text.hideEvidence : text.showEvidence}
        </button>
      </div>
      {title ? <h3 className={styles.title}>{title}</h3> : null}
      {open ? (
        <div className={styles.body} id={panelId}>
          {excerpts.map((excerpt, index) => (
            <p className={styles.excerpt} key={`${citationId}-${index}`}>{excerpt}</p>
          ))}
          {excerpts.length === 0 ? <p className={styles.missing}>{text.noSourceLink}</p> : null}
          {safeUrl ? (
            <p>
              <span>{text.visitSource}: </span>
              <a className={styles.link} href={safeUrl} target="_blank" rel="noopener noreferrer">
                {safeUrl}
                <span className="sr-only"> ({text.opensNewTab})</span>
              </a>
            </p>
          ) : (
            <p className={styles.missing}>{text.noSourceLink}</p>
          )}
          {citationId ? (
            <p className={styles.checked}><span>{text.citationIdLabel}: </span>{citationId}</p>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
