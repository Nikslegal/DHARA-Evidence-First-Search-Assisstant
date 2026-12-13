import { useState } from "react";
import { copy } from "../content/copy";
import type { Evidence, Language } from "../types/chat";
import { formatStamp } from "../utils/format";
import { VerificationBadge } from "./VerificationBadge";
import styles from "./EvidenceCard.module.css";

interface EvidenceCardProps {
  cardId: string;
  evidence: Evidence;
  language: Language;
  defaultOpen?: boolean;
}

export function EvidenceCard({ cardId, evidence, language, defaultOpen = true }: EvidenceCardProps) {
  const text = copy[language];
  const [open, setOpen] = useState(defaultOpen);
  const verified = evidence.status === "verified" && Boolean(evidence.url && evidence.lastVerified);
  const panelId = `evidence-${cardId}`;

  return (
    <section className={styles.card} aria-label={text.evidenceLabel}>
      <div className={styles.top}>
        <VerificationBadge
          tone={verified ? "verified" : "sample"}
          label={verified ? text.sourceVerified : text.samplePreview}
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
      <h3 className={styles.title}>{evidence.title}</h3>
      {open ? (
        <div className={styles.body} id={panelId}>
          <p className={styles.excerpt}>{evidence.excerpt}</p>
          {verified && evidence.url ? (
            <p>
              <a className={styles.link} href={evidence.url} target="_blank" rel="noopener noreferrer">
                {text.visitSource}
                <span className="sr-only"> ({text.opensNewTab})</span>
              </a>
            </p>
          ) : (
            <p className={styles.missing}>{text.noSourceLink}</p>
          )}
          <p className={styles.checked}>
            <span>{text.lastVerified}: </span>
            {verified && evidence.lastVerified ? formatStamp(evidence.lastVerified, language) : text.notVerified}
          </p>
        </div>
      ) : null}
    </section>
  );
}
