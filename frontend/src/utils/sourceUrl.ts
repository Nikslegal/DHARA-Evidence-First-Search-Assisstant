// Mirrors backend/app/core/config.py defaults and app/evidence/engine.py host rules.
const approvedHostRoots = ["au.bank.in", "www.au.bank.in"] as const;

/** Return a safe HTTPS AU Bank source URL, or null when it is outside backend defaults. */
export function approvedAuBankSourceUrl(raw: string): string | null {
  if (!raw || raw.trim() !== raw || /[\\\u0000-\u0020\u007f]/u.test(raw)) return null;
  const authority = raw.match(/^https:\/\/([^/?#]*)/i)?.[1];
  if (!authority || authority.includes("@") || authority.endsWith(":")) return null;

  try {
    const parsed = new URL(raw);
    const hostname = parsed.hostname.toLowerCase().replace(/\.$/, "");
    const hostAllowed = approvedHostRoots.some((root) => hostname === root || hostname.endsWith(`.${root}`));
    if (
      parsed.protocol !== "https:" ||
      !hostAllowed ||
      parsed.username !== "" ||
      parsed.password !== "" ||
      (parsed.port !== "" && parsed.port !== "443")
    ) return null;
    return parsed.href;
  } catch {
    return null;
  }
}
