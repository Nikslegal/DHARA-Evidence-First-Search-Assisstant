# DHARA Security Audit

Audit date: 2026-12-17

Scope: read-only review of FastAPI routes, evidence generation and verification,
retrieval, crawl/ingestion/publishing, admin controls, frontend session/API
handling, and existing tests. No crawl, migration, indexing, publishing, external
request, secret read, or source-code change was performed.

## Executive Summary

The repository has substantial evidence-integrity and fail-closed claim
verification controls. The implementation also has no confirmed malicious
customer-data exposure or confirmed production credential leak in the reviewed
files. Several deployment and real-corpus controls are not yet provable:

- Crawled sitemap and robots discovery clients follow redirects automatically.
- Refresh locking and failed-authentication limiting are process-local.
- Admin HTTP transport is not rejected in production configuration.
- PostgreSQL publishing can leave source-absent target documents behind.
- Sensitive-document exclusion was not demonstrated with real data.
- Chat traffic has no general application rate limit.
- Multi-turn context is frontend-only; the backend API accepts only the current query.

## Remediation Status at Audit Follow-Up

- Sitemap and robots redirect handling now disables automatic redirects and validates
  each redirect hop against HTTPS and configured allowed hosts.
- Production settings now reject HTTP CORS origins.
- Chat requests now have a bounded process-local rate limit.
- PostgreSQL refresh operations now attempt an advisory lock for cross-worker
  serialization in addition to the process-local lock.
- Shared distributed authentication/rate-limit state, real-corpus deletion and
  sensitive-exclusion enforcement remain blocked by infrastructure/corpus handover
  and are not claimed as implemented.

## Finding Summary

| Finding ID | Severity | Category | Status |
|---|---|---|---|
| DHARA-SEC-001 | Medium | SSRF / unsafe redirects | Confirmed code issue |
| DHARA-SEC-002 | Medium | Refresh data integrity | Confirmed process-local limit |
| DHARA-SEC-003 | Medium | Admin transport security | Confirmed configuration gap |
| DHARA-SEC-004 | Medium | Authentication brute-force resistance | Confirmed process-local limit |
| DHARA-SEC-005 | High | Sensitive/stale corpus retention | Confirmed publisher behavior; real impact verification needed |
| DHARA-SEC-006 | Medium | Sensitive document exclusion | Requires real corpus verification |
| DHARA-SEC-007 | Medium | Direct and indirect prompt injection | Defenses implemented; model-level guarantee not verified |
| DHARA-SEC-008 | Low | Chat API availability | Confirmed missing general rate limit |
| DHARA-SEC-009 | Low | Server-side conversation isolation | Backend context is absent, but no server cross-conversation data store was found |

## Detailed Findings

### DHARA-SEC-001

- **Security category:** SSRF / unsafe redirects
- **Severity:** Medium
- **Confirmed:** Unsafe redirect behavior is confirmed by code.
- **Runtime verification required:** Internal target reachability and deployment network exposure.
- **Affected files and functions:**
  - `backend/app/crawler/sitemap.py`, `discover_sitemaps()`, lines 478-480 and 536-538
  - `backend/app/crawler/robots.py`, `fetch_robots_txt()`, lines 298-304
- **Evidence:** Both discovery clients instantiate `httpx.Client(..., follow_redirects=True)`.
  Sitemap discovery records `response.url` after the request but does not re-run
  host allowlist and private-network validation on the final URL. Robots discovery
  returns the redirected response directly.
- **Attack scenario:** A permitted host or CDN endpoint redirects robots.txt or a
  sitemap to an internal HTTP service or private address. A malicious sitemap
  response could also redirect discovery toward a public or internal target.
- **Impact:** Internal network probing or crawler-origin SSRF. Response exfiltration
  is not demonstrated, and the impact depends on reachable internal services.
- **Recommended remediation:** Disable automatic redirects. Validate every hop
  against scheme, port, host allowlist, private/link-local IP ranges and resolved
  addresses before sending the next request. Reject HTTPS-to-HTTP redirects.
- **Suggested automated test:** Mock allowed-host redirects to loopback, RFC1918,
  IPv6 loopback, link-local addresses and an out-of-scope public host. Assert no
  redirected request is sent and the run records a blocked/failed redirect.

### DHARA-SEC-002

- **Security category:** Refresh data integrity / concurrency
- **Severity:** Medium
- **Confirmed:** No distributed refresh lock exists in the implementation.
- **Runtime verification required:** Multi-worker deployment behavior.
- **Affected files and functions:**
  - `backend/app/services/admin_refresh.py`, `AdminRefreshManager.start()`
  - `backend/app/services/admin_refresh.py`, `AdminRefreshManager._run()`
  - `_active_job_id`, `_lock`, `_jobs`
- **Evidence:** `_active_job_id` and `_lock` are instance-local. Each FastAPI
  worker can create a separate `AdminRefreshManager`; no database advisory lock,
  durable job row or filesystem lease is used.
- **Attack scenario:** An authorized client starts refreshes in separate workers.
  Two crawl/index/publish operations act on the same source and target concurrently.
- **Impact:** Partial or inconsistent corpus publication, stale status/history
  after restart, and SQLite/PostgreSQL race risk.
- **Recommended remediation:** Use a durable PostgreSQL advisory lock or unique
  active job row with lease and heartbeat. Add crash recovery and route job status
  through durable state.
- **Suggested automated test:** Start two `AdminRefreshManager` instances and assert
  only one active refresh; include crash/restart and stale-leased-job recovery.

### DHARA-SEC-003

- **Security category:** Admin transport security
- **Severity:** Medium
- **Confirmed:** Production startup does not reject HTTP CORS/API origins.
- **Runtime verification required:** Whether any deployment exposes HTTP.
- **Affected files and functions:**
  - `backend/app/core/config.py`, `Settings.validate_api_cors_origins()`
  - `backend/app/main.py`, `create_app()`
  - `backend/app/llm/ollama.py`, local Ollama restriction is separate
- **Evidence:** CORS validation accepts `http://` origins. Production validation
  requires PostgreSQL but not HTTPS, HSTS or an HTTP redirect policy.
- **Attack scenario:** A remote deployment exposes the API or a proxy accepts HTTP.
  The bearer token is sent as an Authorization header and can be intercepted.
- **Impact:** Admin credential theft and unauthorized read/refresh operations.
- **Recommended remediation:** Reject HTTP API/CORS configuration in production,
  require HTTPS at the deployment edge, configure HSTS and HTTP-to-HTTPS redirects,
  and consider short-lived sessions or rotating credentials.
- **Suggested automated test:** Production-style settings containing HTTP origin
  must be rejected or routed to HTTPS. Verify HTTP requests receive no bearer
  credential acceptance behind the proxy.

### DHARA-SEC-004

- **Security category:** Authentication brute-force resistance
- **Severity:** Medium
- **Confirmed:** Failed authentication state is process-local.
- **Runtime verification required:** Worker count and trusted proxy configuration.
- **Affected files and functions:**
  - `backend/app/api/dependencies.py`, `_failed_attempts`
  - `backend/app/api/dependencies.py`, `require_admin()`
- **Evidence:** `_failed_attempts` is a module dictionary keyed only by
  `request.client.host`. Ten failures in 60 seconds apply per worker process.
  Restarting a worker clears state.
- **Attack scenario:** A load balancer distributes guesses across multiple workers,
  or workers restart; no worker accumulates the full threshold.
- **Impact:** Reduced resistance to repeated token guessing.
- **Recommended remediation:** Store rate-limit state in a shared cache/database,
  account for trusted reverse proxy addresses, and add lockout/alert telemetry.
- **Suggested automated test:** Send attempts across two worker instances and a
  restarted worker. Assert a shared lockout remains effective.

### DHARA-SEC-005

- **Security category:** Corpus deletion / stale sensitive retention
- **Severity:** High
- **Confirmed:** The publisher upserts URL/document/page/chunk records but does not
  delete source-absent PostgreSQL documents or crawl URL states.
- **Runtime verification required:** Whether stale rows exist in a real publication.
- **Affected files and functions:**
  - `backend/app/ingestion/postgresql_publisher.py`, `_sync_url_states()`
  - `_sync_documents()`, `_sync_pages()`, `_sync_chunks()`
- **Evidence:** `_sync_url_states()` inserts or updates source rows. `_sync_documents()`
  does not remove target-only documents. Page/chunk reconciliation removes only
  superseded rows for documents present in the source.
- **Attack scenario:** A sensitive or removed document is left in PostgreSQL after
  the source SQLite exclusion/reindexing process removes it. Retrieval may continue
  to return stale evidence.
- **Impact:** A deleted or excluded document could remain customer-facing; the
  active corpus may contain stale or unauthorized evidence.
- **Recommended remediation:** Implement a publish manifest and explicit safe
  deletion/tombstone reconciliation, or replace the active corpus only after a
  verified transaction. Require a verified sensitive-exclusion set.
- **Suggested automated test:** Publish source A, remove an existing source
  document and an excluded URL, publish again, and assert target-only records are
  removed and no stale chunks remain.

### DHARA-SEC-006

- **Security category:** Sensitive document exclusion
- **Severity:** Medium
- **Confirmed:** Crawl policy has selective exclusion, but a real SARFAESI
  document 3194 zero-chunk proof was not available.
- **Runtime verification required:** PostgreSQL corpus and ID/URL mapping.
- **Affected files and functions:**
  - `backend/app/crawler/sitemap.py`, crawl scope and direct sensitive routes
  - `backend/app/ingestion/pipeline.py`, inventory eligibility and `_upsert_extracted_document()`
  - `backend/app/ingestion/indexer.py`, `run_indexing_pipeline()`
  - `backend/app/ingestion/postgresql_publisher.py`, `_sync_documents()` and `_sync_chunks()`
- **Evidence:** The repository has exclusion policy code and integration documentation,
  but no verified identifier or test for document 3194 in the source or repository.
- **Attack scenario:** A crawler record or PDF is retained after policy extraction,
  chunked and published despite being sensitive or personal.
- **Impact:** Customer-facing retrieval of SARFAESI or personal borrower information.
- **Recommended remediation:** Carry an explicit exclusion manifest through crawl,
  extraction, chunking and publishing. Reject a publish if excluded IDs/URLs have
  chunks. Perform a zero-chunk proof on document 3194.
- **Suggested automated test:** Use a synthetic 3194 fixture and assert one crawl
  record can exist while zero document chunks and zero PostgreSQL retrieval rows
  exist for it.

### DHARA-SEC-007

- **Security category:** Direct and indirect prompt injection
- **Severity:** Medium
- **Confirmed:** Prompt and structural defenses exist.
- **Runtime verification required:** Resistance against real provider/model behavior
  and a real malicious corpus.
- **Affected files and functions:**
  - `backend/app/generation/engine.py`, `_SYSTEM_PROMPT`, `_build_prompt()`,
    `_parse_draft()`, `generate_answer()`
  - `backend/app/verification/engine.py`, `_SYSTEM_PROMPT`, `_parse_assessment()`,
    `_prompt()`, `verify_answer_claims()`
  - `backend/app/evidence/engine.py`, `build_evidence_bundle()`
- **Evidence:** Evidence text is serialized as untrusted data. Generator and verifier
  prompts prohibit instructions in evidence and require JSON. Duplicate JSON keys,
  unknown fields and invalid evidence IDs are rejected. Existing tests cover injected
  text and unsupported claims.
- **Attack scenario:** Retrieved HTML/PDF text asks the model to ignore source
  restrictions, reveal prompts/secrets or add unsupported banking facts.
- **Impact:** Prompt injection may cause unsupported or misleading generated claims.
  Claim verification and URL/provenance validation reduce but do not eliminate
  model-dependent risk.
- **Recommended remediation:** Keep evidence/source separation. Consider an
  independent deterministic policy classifier for direct secret/prompt requests,
  add canonical prompt-injection corpus tests, and continue fail-closed verification.
- **Suggested automated test:** Include direct system-prompt requests, role override,
  hidden instruction, secret request, mixed legitimate/malicious evidence, conflicting
  evidence and unsupported claim cases.

### DHARA-SEC-008

- **Security category:** API availability
- **Severity:** Low
- **Confirmed:** No general chat or admin route rate limit exists beyond the
  process-local admin failed-authentication counter.
- **Runtime verification required:** Reverse-proxy or gateway limits.
- **Affected files and functions:**
  - `backend/app/api/routes.py`, `chat()`
  - `backend/app/main.py`, middleware configuration
- **Attack scenario:** Repeated chat requests trigger retrieval, Ollama generation
  and claim verification, consuming CPU, memory and inference capacity.
- **Impact:** Resource exhaustion and degraded availability.
- **Recommended remediation:** Add a gateway or shared application rate limit,
  per-IP/per-token quotas and bounded concurrency for Ollama and embedding work.
- **Suggested automated test:** Send burst and sustained chat traffic in an isolated
  test service and assert limits return sanitized `429` responses.

### DHARA-SEC-009

- **Security category:** Conversation isolation
- **Severity:** Low
- **Confirmed:** The backend chat request schema has no conversation ID or server
  conversation-history state.
- **Runtime verification required:** Whether a future multi-turn implementation
  introduces server-side history and isolation.
- **Affected files and functions:**
  - `backend/app/schemas/answer.py`, `AnswerRequest`
  - `backend/app/services/chat.py`, `ChatService.handle_chat()`
  - `frontend/src/hooks/useChat.ts`, conversation state
- **Evidence:** Only `query`, `requested_language` and `max_output_tokens` are sent
  to the backend. Previous assistant answers and conversation history are not sent
  or loaded by the backend.
- **Attack scenario:** A future implementation that adds conversation storage could
  accidentally expose another user's history if conversation IDs are not scoped,
  although no such server history currently exists.
- **Impact:** No confirmed cross-conversation leak in the current implementation;
  multi-turn isolation is not implemented or verifiable on the backend.
- **Recommended remediation:** For server-side follow-ups, use opaque conversation
  IDs, authenticated user/session ownership, server-side authorization, TTL and
  maximum history bounds.
- **Suggested automated test:** Attempt cross-conversation reads and writes with
  different principals; assert no data is returned or modified.

## Security Strengths

- Evidence URLs require HTTPS, allowlisted hosts, no credentials and no fragments.
- Retrieved text is serialized and labeled untrusted evidence.
- Duplicate JSON keys and non-JSON constants are rejected.
- Unknown Pydantic fields are generally rejected.
- Claim verification is fail-closed and retains only supported claims.
- Exact evidence quotes are checked against the supplied excerpt.
- Invalid provenance, empty text, bad hashes and duplicate chunk IDs are excluded.
- PostgreSQL lexical queries use parameterized `plainto_tsquery`.
- SQLite publishing uses a read-only source connection and PostgreSQL transaction.
- Ollama endpoint use is restricted to loopback HTTP with redirects disabled.
- Page fetch redirects are manually validated hop-by-hop.
- Admin routes use constant-time token comparison and return sanitized errors.
- CORS has explicit origins and a limited header allowlist.
- Frontend Admin tokens are kept in React memory rather than browser storage.
- Existing tests cover prompt injection, malformed evidence, unsupported claims,
  CORS, invalid Admin credentials and publishing disabled/enabled behavior.

## Potential Vulnerabilities Requiring Verification

- Sitemap/robots redirect SSRF behavior.
- Remote HTTPS and reverse-proxy deployment configuration.
- Shared brute-force and refresh coordination in multi-worker deployments.
- PostgreSQL role, privileges and migration runtime state.
- Real SARFAESI exclusion and stale publication behavior.
- Real-corpus prompt injection resistance.
- Real-corpus language quality and evidence citation relevance.

## Missing Security Controls

- Distributed authentication lockout and refresh locking.
- Chat and refresh gateway/application rate limiting.
- HTTPS/startup enforcement.
- Durable refresh history and crash recovery.
- Explicit sensitive-document manifest enforcement.
- Source-absent target deletion reconciliation.
- Server-side multi-turn authorization and isolation.
- Security logging/telemetry for repeated Admin failures.
- A repository-maintained automated prompt-injection corpus.
- Real-corpus citation and unsupported-claim benchmark.

## Security Test Cases to Implement

1. Allowed-host robots/sitemap redirect to loopback, RFC1918 and out-of-scope host.
2. Missing, malformed, overlong and invalid-scheme bearer headers.
3. Shared failed-auth lockout across workers.
4. Concurrent refresh jobs across two manager instances.
5. Refresh lock release after success and failure.
6. Publishing disabled/enabled with strict boolean input.
7. Raw exception text, SQL, paths and credentials absent from responses/log display.
8. Direct prompt injection: system-prompt disclosure and role override.
9. Indirect prompt injection in mixed HTML/PDF evidence.
10. Unknown evidence IDs, fabricated citations and unrelated evidence.
11. Duplicate JSON keys, unexpected fields and malformed provider JSON.
12. Excessively long provider claims and missing claim references.
13. Conflicting/outdated evidence and abstention accuracy.
14. Sensitive document 3194 present in crawl state but absent from retrieval.
15. Source-absent document removal and stale chunk/page deletion.
16. Malformed HTML/PDF extraction and provenance metadata.
17. Cross-conversation isolation if server-side conversation state is added.

## Components Not Yet Validated Without PostgreSQL

- Real `search_vector` trigger behavior.
- Real pgvector population and cosine retrieval.
- Lexical/vector hybrid rankings over a real corpus.
- Real-corpus SARFAESI exclusion.
- Publishing stale/deletion behavior.
- Document 3194 zero-chunk proof.
- Production database privilege and row isolation.
- Multi-worker refresh and database lock behavior.
- Real-corpus prompt injection and citation accuracy.

## Prioritized Remediation Plan

1. **High:** Implement publish manifest/deletion reconciliation and sensitive
   exclusion verification.
2. **High:** Obtain a real isolated PostgreSQL test environment and validate
   migration, vector, trigger and stale-document behavior.
3. **Medium:** Disable/fix sitemap and robots discovery redirects.
4. **Medium:** Add distributed Admin lockout and refresh locking.
5. **Medium:** Enforce HTTPS in production startup/deployment.
6. **Medium:** Add chat inference/concurrency limits.
7. **Medium:** Add server-side multi-turn ownership before storing follow-up state.
8. **Low:** Add structured security telemetry and chat error logging.
9. **Low:** Build a real prompt-injection/evidence/citation benchmark corpus.
