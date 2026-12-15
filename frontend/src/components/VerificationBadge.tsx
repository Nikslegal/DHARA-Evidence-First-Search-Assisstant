import styles from "./VerificationBadge.module.css";

interface VerificationBadgeProps {
  label: string;
  tone: "verified" | "sample";
}

export function VerificationBadge({ label, tone }: VerificationBadgeProps) {
  return <span className={`${styles.badge} ${tone === "verified" ? styles.verified : styles.sample}`}>{label}</span>;
}
