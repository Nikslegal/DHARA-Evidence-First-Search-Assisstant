import styles from "./SafeAbstainMessage.module.css";

interface SafeAbstainMessageProps {
  title: string;
  body: string;
}

export function SafeAbstainMessage({ title, body }: SafeAbstainMessageProps) {
  return (
    <div className={styles.note} role="note">
      <h3 className={styles.title}>{title}</h3>
      <p className={styles.body}>{body}</p>
    </div>
  );
}
