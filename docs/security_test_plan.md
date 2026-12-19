# DHARA security regression test plan

## Coverage

Run the dedicated offline regression suite with:

```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest tests\security
```

From the repository root, the equivalent command is:

```powershell
.\.venv\Scripts\python.exe -m pytest backend\tests\security
```

The suite covers:

- **Crawler redirects:** private/unapproved destinations, unsupported schemes,
  redirect-hop limits, host allowlisting, robots rules, and ensuring a blocked
  redirect does not create an extracted document or search chunk.
- **Prompt injection:** direct query instructions and indirect evidence text
  requesting system overrides or secrets remain serialized as user/evidence data.
- **Evidence integrity:** unknown evidence IDs, fabricated provenance, invalid
  citation references, invented quotes, unsupported claims, and conflicting
  evidence must be rejected or result in abstention.
- **Admin API:** bearer-token validation, per-process failed-authentication
  throttling, refresh authorization and input validation, and response secrecy.
- **Chat API:** payload limits, rate limiting and reset, concurrent request
  independence, and the current stateless request boundary.
- **Configuration:** production HTTPS CORS requirements and unsafe-origin
  rejection.
- **Sensitive-document/publisher boundary:** skipped-document indexing and
  source-absent reconciliation contracts use only temporary SQLite fixtures.

All provider responses, HTTP responses, and source documents in these tests are
synthetic fixtures. The tests do not read `.env`, use live provider credentials,
contact AU Bank or other external hosts, run a live crawl, or invoke the public
publishing workflow. Temporary database tests create only test-owned files.

## Known gaps and interpretation

- The source-absent target-document reconciliation contract remains an expected
  failure in the isolated helper test: the publisher helper does not implement
  this deletion behavior. This task intentionally does not implement it.
- Redirect validation now rejects unsupported/malformed targets before making a
  request,   inventory exclusions transition previously successful crawl states to
  `skipped`, ineligible states are excluded from indexing and lose any existing
  chunks while retaining crawl/document records, and refresh logs retain only
  safe job/stage/exception-type diagnostics.
- Source-absent reconciliation is exercised only at the helper level with
  temporary SQLite. This does **not** prove PostgreSQL behavior. The PostgreSQL
  integration placeholder is skipped because exercising reconciliation requires
  the publishing operation, which this test plan forbids.
- Prompt tests verify the prompt/data boundary and fail-closed wrapper behavior
  with fake providers. They do not prove that any real model will resist prompt
  injection, refuse to disclose a real secret, or correctly assess semantic
  entailment.
- The chat concurrency and rate-limit tests run in one process. They do not
  validate a multi-worker deployment, a shared/distributed limiter, or proxy
  identity configuration. The backend currently has no server-side conversation
  history or authenticated user ownership; the isolation test covers only
  independent request payload/response handling.
- Redirect tests use mocked HTTP clients and hostnames. They do not validate
  live DNS resolution, DNS rebinding, network egress controls, or deployed proxy
  behavior.
- No PostgreSQL integration test, migration, production service, or real database
  is used by this security suite.

## Relevant existing offline tests

The new tests complement existing tests for sitemap discovery, crawling,
generation, claim verification, evidence preparation, admin routes, API schemas,
chat orchestration, and temporary-SQLite indexing. Example run from `backend`:

```powershell
..\.venv\Scripts\python.exe -m pytest `
  tests\security `
  tests\test_sitemap.py `
  tests\test_crawler_pipeline.py `
  tests\test_answer_generation.py `
  tests\test_claim_verification.py `
  tests\test_evidence_engine.py `
  tests\test_admin_api.py `
  tests\test_api.py `
  tests\test_api_schemas.py `
  tests\test_chat_service.py `
  tests\test_chunking_and_indexing.py
```

Do not run `tests\test_postgresql_publisher.py` as part of this security plan:
its test cases execute the publishing workflow even when configured to use
temporary SQLite. PostgreSQL and multi-worker controls remain unverified here.
