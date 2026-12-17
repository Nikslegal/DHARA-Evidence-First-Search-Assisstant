# DHARA evaluation methodology

The existing offline test suite verifies chat schemas, evidence provenance,
retrieval, verification, and API fail-closed behavior. Corpus benchmark cases
must use verified official AU Bank URLs and human-reviewed reference answers.

Where data permits, report retrieval Recall@5, MRR@5, nDCG@5 and answer metrics
including citation precision/coverage, unsupported claim rate, and abstention
accuracy. Report sample count, language, scoring method, latency percentiles,
unverified cases, and limitations separately.

Synthetic fixtures are test fixtures only and must not be presented as official
bank facts, rates, eligibility rules, or source URLs.
