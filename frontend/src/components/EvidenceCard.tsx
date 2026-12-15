import { useState } from "react";
import { copy } from "../content/copy";
import type { Citation, Language } from "../types/chat";
import { VerificationBadge } from "./VerificationBadge";
import { approvedAuBankSourceUrl } from "../utils/sourceUrl";
import styles from "./EvidenceCard.module.css";

interface EvidenceCardProps {
  cardId: string;
  evidence: Citation;
  language: Language;
  defaultOpen?: boolean;
}

export function EvidenceCard({ cardId, evidence, language, defaultOpen = true }: EvidenceCardProps) {
  const text = copy[language];
  const [open, setOpen] = useState(defaultOpen);
  const panelId = `evidence-${cardId}`;
  const safeUrl = approvedAuBankSourceUrl(evidence.url);

  return (
    <section className={styles.card} aria-label={text.evidenceLabel}>
      <div className={styles.top}>
        <VerificationBadge
          tone={evidence.verified ? "verified" : "sample"}
          label={evidence.verified ? text.sourceVerified : safeUrl ? text.samplePreview : text.sourceUnavailable}
        />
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
      {evidence.title ? <h3 className={styles.title}>{evidence.title}</h3> : null}
      {open ? (
        <div className={styles.body} id={panelId}>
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
          <p className={styles.checked}><span>{text.citationIdLabel}: </span>{evidence.citationId}</p>
        </div>
      ) : null}
    </section>
  );
}
