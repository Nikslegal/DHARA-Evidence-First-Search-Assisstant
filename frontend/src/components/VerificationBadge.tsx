import styles from "./VerificationBadge.module.css";

interface VerificationBadgeProps {
  label: string;
  tone: "verified" | "partial" | "neutral";
}

export function VerificationBadge({ label, tone }: VerificationBadgeProps) {
  const toneClass = tone === "verified" ? styles.verified : tone === "partial" ? styles.partial : styles.neutral;
  return <span className={`${styles.badge} ${toneClass}`}>{label}</span>;
}
