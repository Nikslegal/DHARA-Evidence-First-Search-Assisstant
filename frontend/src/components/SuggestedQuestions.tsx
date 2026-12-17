import styles from "./SuggestedQuestions.module.css";

interface SuggestedQuestionsProps {
  heading: string;
  questions: readonly string[];
  disabled: boolean;
  onSelect: (question: string) => void;
}

export function SuggestedQuestions({ heading, questions, disabled, onSelect }: SuggestedQuestionsProps) {
  return (
    <section className={styles.section} aria-labelledby="suggested-heading">
      <h3 id="suggested-heading" className={styles.heading}>
        {heading}
      </h3>
      <div className={styles.grid}>
        {questions.map((question, index) => (
          <button
            key={question}
            type="button"
            className={styles.card}
            disabled={disabled}
            onClick={() => onSelect(question)}
          >
            <span className={styles.index}>{String(index + 1).padStart(2, "0")}</span>
            <span className={styles.question}>{question}</span>
          </button>
        ))}
      </div>
    </section>
  );
}
