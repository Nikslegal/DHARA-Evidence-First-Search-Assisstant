import { describe, expect, it } from "vitest";
import { approvedAuBankSourceUrl } from "./sourceUrl";

describe("approvedAuBankSourceUrl", () => {
  it.each([
    "https://au.bank.in/page",
    "https://www.au.bank.in/page",
  ])("accepts backend-approved AU Bank hosts: %s", (url) => {
    expect(approvedAuBankSourceUrl(url)).not.toBeNull();
  });

  it.each([
    "https://au.bank.in.evil.invalid/page",
    "https://evilau.bank.in/page",
    "https://docs.au.bank.in/page",
    "http://au.bank.in/page",
    "https://user@au.bank.in/page",
    "https://@au.bank.in/page",
    "https://au.bank.in:8443/page",
    "javascript:alert(1)",
  ])("rejects unsafe or non-approved source URL: %s", (url) => {
    expect(approvedAuBankSourceUrl(url)).toBeNull();
  });
});
