import { categories } from "../content/faqs";
import type { CategoryId } from "../types/chat";
import type { Language } from "../types/chat";
import { copy } from "../content/copy";
import styles from "./CategorySelector.module.css";

interface CategorySelectorProps {
  value: CategoryId;
  onChange: (category: CategoryId) => void;
  language: Language;
}

export function CategorySelector({ value, onChange, language }: CategorySelectorProps) {
  const text = copy[language];
  return (
    <div className={styles.grid} role="group" aria-label={text.chooseTopic}>
      {categories.map((category) => (
        <button
          key={category.id}
          className={`${styles.card} ${value === category.id ? styles.selected : ""}`}
          type="button"
          title={text.categoryDescriptions[category.id]}
          aria-pressed={value === category.id}
          onClick={() => onChange(category.id)}
        >
          <span className={styles.icon} aria-hidden="true">{category.icon}</span>
          <span>{text.categories[category.id]}</span>
        </button>
      ))}
    </div>
  );
}
