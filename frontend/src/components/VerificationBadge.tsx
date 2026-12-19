import styles from "./VerificationBadge.module.css";

interface VerificationBadgeProps {
  label: string;
  tone: "verified" | "sample" | "unverified" | "partial" | "neutral" | "abstained" | "failed";
}

export function VerificationBadge({ label, tone }: VerificationBadgeProps) {
  const toneClass = tone === "verified" ? styles.verified
    : tone === "sample" ? styles.sample
      : tone === "partial" ? styles.partial
        : tone === "abstained" ? styles.abstained
          : tone === "failed" ? styles.failed
            : styles.neutral;
  return <span className={`${styles.badge} ${toneClass}`}>{label}</span>;
}
