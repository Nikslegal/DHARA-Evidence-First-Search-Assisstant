import { useState } from "react";
import { copy } from "../content/copy";
import type { Citation, Language } from "../types/chat";
import { VerificationBadge } from "./VerificationBadge";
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
  const safeUrl = officialHttpsUrl(evidence.url);
  const updatedDate = formatUpdatedDate(evidence.lastUpdated, language);

  return (
    <section className={styles.card} aria-label={text.evidenceLabel}>
      <div className={styles.top}>
        <VerificationBadge
          tone="sample"
          label={safeUrl ? text.samplePreview : text.sourceUnavailable}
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
          {evidence.excerpt ? <p className={styles.excerpt}>{evidence.excerpt}</p> : null}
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
          {evidence.evidenceId ? <p className={styles.checked}><span>{text.evidenceId}: </span>{evidence.evidenceId}</p> : null}
          <p className={styles.checked}><span>{text.lastUpdated}: </span>{updatedDate ?? text.lastUpdatedUnavailable}</p>
        </div>
      ) : null}
    </section>
  );
}

function officialHttpsUrl(raw: string): string | null {
  try {
    const parsed = new URL(raw);
    if (parsed.protocol !== "https:" || parsed.username || parsed.password) return null;
    return parsed.href;
  } catch {
    return null;
  }
}

function formatUpdatedDate(raw: string | undefined, language: Language): string | null {
  if (!raw || !/^\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?$/i.test(raw)) return null;
  const date = new Date(raw);
  if (!Number.isFinite(date.getTime())) return null;
  const dateOnly = /^\d{4}-\d{2}-\d{2}$/.test(raw);
  if (dateOnly && date.toISOString().slice(0, 10) !== raw) return null;
  return new Intl.DateTimeFormat(language === "hi" ? "hi-IN" : "en-IN", { dateStyle: "medium" }).format(date);
}
