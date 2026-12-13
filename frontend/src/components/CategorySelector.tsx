import { categories } from "../content/faqs";
import type { CategoryId } from "../types/chat";
import styles from "./CategorySelector.module.css";

interface CategorySelectorProps {
  value: CategoryId;
  onChange: (category: CategoryId) => void;
}

export function CategorySelector({ value, onChange }: CategorySelectorProps) {
  return (
    <div className={styles.grid} role="group" aria-label="Choose a banking topic">
      {categories.map((category) => (
        <button
          key={category.id}
          className={`${styles.card} ${value === category.id ? styles.selected : ""}`}
          type="button"
          aria-pressed={value === category.id}
          onClick={() => onChange(category.id)}
        >
          <span className={styles.icon} aria-hidden="true">{category.icon}</span>
          <span>{category.label}</span>
        </button>
      ))}
    </div>
  );
}
