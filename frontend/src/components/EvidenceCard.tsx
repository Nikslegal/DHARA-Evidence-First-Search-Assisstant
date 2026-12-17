import { useState } from "react";
import { copy } from "../content/copy";
import type { CitationEvidence, Language } from "../types/chat";
import styles from "./EvidenceCard.module.css";

interface EvidenceCardProps {
  cardId: string;
  citation: CitationEvidence;
  language: Language;
  defaultOpen?: boolean;
}

export function EvidenceCard({ cardId, citation, language, defaultOpen = true }: EvidenceCardProps) {
  const text = copy[language];
  const [open, setOpen] = useState(defaultOpen);
  const panelId = `evidence-${cardId}`;

  return (
    <section className={styles.card} aria-label={text.evidenceLabel}>
      <div className={styles.top}>
        <span className={styles.context}>{text.citationContext}</span>
        <button type="button" className={styles.toggle} aria-expanded={open} aria-controls={panelId}
          onClick={() => setOpen((current) => !current)}>
          {open ? text.hideEvidence : text.showEvidence}
        </button>
      </div>
      {citation.title ? <h3 className={styles.title}>{citation.title}</h3> : null}
      {open ? (
        <div className={styles.body} id={panelId}>
          {citation.excerpts.map((excerpt, index) => <p className={styles.excerpt} key={`${citation.citationId}-${index}`}>{excerpt}</p>)}
          {citation.excerpts.length === 0 ? <p className={styles.missing}>{text.noSourceLink}</p> : null}
          <p>
            <a className={styles.link} href={citation.url} target="_blank" rel="noopener noreferrer">
              {text.visitSource}<span className="sr-only"> ({text.opensNewTab})</span>
            </a>
          </p>
        </div>
      ) : null}
    </section>
  );
}
