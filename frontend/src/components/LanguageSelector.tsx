import { copy } from "../content/copy";
import type { Language } from "../types/chat";
import styles from "./LanguageSelector.module.css";

interface LanguageSelectorProps {
  language: Language;
  onChange: (language: Language) => void;
}

export function LanguageSelector({ language, onChange }: LanguageSelectorProps) {
  const text = copy[language];
  const options: { id: Language; label: string }[] = [
    { id: "en", label: text.english },
    { id: "hi", label: text.hindi },
  ];

  return (
    <div className={styles.group} role="radiogroup" aria-label={text.languageLabel}>
      {options.map((option) => {
        const selected = language === option.id;
        return (
          <button
            key={option.id}
            type="button"
            role="radio"
            aria-checked={selected}
            className={styles.option}
            onClick={() => onChange(option.id)}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}
