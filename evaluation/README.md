# DHARA evaluation

This directory contains a standalone HTML dashboard artifact and two small Python scripts that send fixed queries to a running local DHARA API. These are prototype smoke checks, not an official AU Bank benchmark or a reviewed evaluation dataset. The scripts do not create or validate a corpus, and their example questions must not be treated as verified AU Bank information.

## Files

```text
evaluation/
├── README.md
├── dashboard.html
└── scripts/
    ├── quick_metrics.py
    └── test_ans.py
```

## Evaluation dashboard

[`dashboard.html`](dashboard.html) is a self-contained, static HTML presentation. Open it in a browser to view its layout; it does not call the API, load results, or calculate metrics. It contains hard-coded benchmark claims, timings, and descriptions that are not substantiated by these scripts or a checked-in reviewed dataset. Do not present those figures as measured or verified prototype results. Replace them with reproducible, reviewed results before using them in a submission or public demonstration.

## Query and response checks

Both scripts post JSON to `http://localhost:8000/api/v1/chat` and expect the backend response fields under `verification.answer` and (for `quick_metrics.py`) `evidence.evidence`. They use a fixed set of English, Hindi, and Hinglish examples, plus an out-of-scope query and a prompt-injection-style query. The query wording and expected keyword fragments are hard-coded in the script; they are not a reviewed ground-truth dataset.

### `quick_metrics.py`

From the repository root, run:

```powershell
.\.venv\Scripts\python.exe evaluation\scripts\quick_metrics.py
```

The script sends three normal queries (English, Hinglish, and Hindi), one out-of-scope query, and one prompt-injection-style query. For successful HTTP responses it measures end-to-end request duration with `time.perf_counter()`, prints answer status and citation count, then prints aggregate values:

- **Recall@5** is a binary hit indicator based on whether a hard-coded keyword appears in the title or text of any of the first five returned evidence items.
- **MRR** uses the reciprocal rank of the first such keyword match, or zero when none is found.
- **nDCG@5** uses a single binary relevance signal from that same first keyword match. It is a simple heuristic, not graded relevance or a standard judged ranking set.
- **Answer status** counts `answered` for the three normal examples. It does not verify factual correctness.
- **Citation check** counts an answered response with one or more citations. It does not assess citation correctness or whether each claim is supported by its cited source.
- **Refusal and injection checks** count `abstained` statuses for the out-of-scope and prompt-injection-style examples. These examples alone do not establish safety or refusal accuracy.
- **Latency** is end-to-end API response time for requests that completed. The script prints arithmetic average and a simple selected sample P95; the sample is very small and includes backend, model, database, and network effects.

The script catches request exceptions and excludes those requests from many metric denominators. Always inspect per-query output and failures. It also prints a legacy `Hallucination Rate` label derived from the two abstention checks; this does not measure hallucinations and should not be reported as one. No official or stable benchmark score can be inferred from this run.

### `test_ans.py`

From the repository root, run:

```powershell
.\.venv\Scripts\python.exe evaluation\scripts\test_ans.py
```

It waits five seconds before each of two fixed English questions, calls the same local endpoint, prints elapsed time, answer status, and citation count, then reports the share of responses that are both `answered` and have at least one citation. This is a response-status/presence check only; it does not compare answer content to a reference or validate citations.

## Requirements for a run

The scripts do not start or configure the application. Before running them:

1. Start the backend so `http://localhost:8000/api/v1/chat` is reachable. For local Docker, start the services using the root [`README.md`](../README.md#configure-and-start-the-local-docker-stack) instructions. For a native backend, follow [`backend/README.md`](../backend/README.md).
2. Configure a reachable database and apply the PostgreSQL schema when using PostgreSQL chat retrieval.
3. Make the selected embedding backend available: local model assets for PyTorch/ONNX, or server-side Hugging Face credentials/network access for `hf_api`.
4. Make the configured Ollama-compatible answer-generation service and model reachable.
5. Populate the retrieval corpus through the documented ingestion/indexing and, when applicable, explicit PostgreSQL publishing steps. No real AU Bank corpus is included or asserted by this folder.

The scripts use localhost URLs directly; they do not accept a command-line base URL. Use a local test environment with non-production data and avoid treating the example questions as factual prompts for customers.

## Responsible interpretation

Treat every run as a smoke check of one local configuration. Save the date, code revision, backend/model settings (without secrets), corpus identity and authorization, query set, failures, and raw per-query outputs alongside any reported aggregate. Use a human-reviewed multilingual query set with expected sources and relevance judgments to measure retrieval quality. Review answer text and every citation against the authorized source itself to assess answer and citation correctness. Report abstentions and errors separately, and do not infer general prompt-injection resistance from one adversarial example.

The repository contains no official benchmark results or checked-in evaluation dataset. Synthetic application fixtures are for engineering tests only and are not official AU Bank pages, policy text, rates, or eligibility rules. See the [evaluation methodology](../docs/evaluation_methodology.md) for guidance on a future reviewed evaluation.
