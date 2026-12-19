# DHARA security threat model

## Controls

- Admin routes are backend-protected with a configured bearer token and constant
  time comparison.
- Authentication failures are rate limited in process.
- Chat request schemas validate size and fields.
- CORS uses explicit origins and no wildcard.
- Chat exceptions return sanitized public details.
- Retrieved content is evidence, not instructions; claim verification remains
  fail-closed.
- Crawl scope, robots policy, and URL exclusions remain enforced.

## Residual risks

- Prompt injection cannot be eliminated completely.
- The local refresh lock does not coordinate multiple API processes.
- The bearer token mechanism is not a complete user identity system.
- Browser session storage is not a substitute for server-side sessions or MFA.
- Real-world evidence quality, exclusion completeness, and Hindi/Hinglish
  evaluation require an authorized corpus and human review.
