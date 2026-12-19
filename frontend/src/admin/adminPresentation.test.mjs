import assert from "node:assert/strict";
import test from "node:test";
import { readFile } from "node:fs/promises";
import ts from "typescript";

const source = await readFile(new URL("./adminPresentation.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ES2022, target: ts.ScriptTarget.ES2022 },
}).outputText;
const moduleUrl = `data:text/javascript;base64,${Buffer.from(compiled).toString("base64")}`;
const presentation = await import(moduleUrl);

test("dashboard presentation distinguishes loading, success, empty, and error", () => {
  assert.equal(presentation.dashboardState(true, "", false), "loading");
  assert.equal(presentation.dashboardState(false, "Unavailable", false), "error");
  assert.equal(presentation.dashboardState(false, "Unavailable", false, true), "temporarily_unavailable");
  assert.equal(presentation.dashboardState(false, "", true), "success");
  assert.equal(presentation.dashboardState(false, "", false), "empty");
});

test("successful and empty fixture shape detection", () => {
  const empty = {
    health: { sqlite_crawl_store: "connected" },
    total_documents: 0,
    total_chunks: 0,
    crawl: { total_discovered_urls: 0 },
    index: { documents_scanned: 0, total_chunks: 0 },
  };
  const live = { ...empty, total_documents: 3, total_chunks: 12 };
  assert.equal(presentation.isEmptyOverview(empty), true);
  assert.equal(presentation.isEmptyOverview(live), false);
  assert.equal(
    presentation.isEmptyOverview({
      ...empty,
      health: { sqlite_crawl_store: "not_configured" },
    }),
    false,
  );
});

test("SQLite data availability never renders placeholder counts as measurements", () => {
  const states = [
    ["connected", "available", 0],
    ["not_configured", "not_configured", "Not configured"],
    ["not_connected", "not_connected", "Not connected"],
    ["unavailable", "unavailable", "Unavailable"],
    [undefined, "loading", "Loading"],
    [undefined, "temporarily_unavailable", "Temporarily unavailable"],
    [undefined, "error", "Error"],
  ];

  for (const [status, expectedState, expectedValue] of states) {
    const options = expectedState === "loading"
      ? { loading: true }
      : expectedState === "temporarily_unavailable"
        ? { temporarilyUnavailable: true }
        : expectedState === "error"
          ? { error: true }
          : {};
    const state = presentation.dataAvailability(status, options);
    assert.equal(state, expectedState);
    assert.equal(presentation.displayMetric(0, state), expectedValue);
  }
});

test("database integration labels reflect actual configured state", () => {
  assert.equal(
    presentation.availabilityLabel(
      presentation.dataAvailability("connected"),
    ),
    "Available",
  );
  assert.equal(
    presentation.availabilityLabel(
      presentation.dataAvailability("not_configured"),
    ),
    "Not configured",
  );
  assert.equal(
    presentation.availabilityLabel(
      presentation.dataAvailability("not_connected"),
    ),
    "Not connected",
  );
  assert.equal(
    presentation.availabilityLabel(
      presentation.dataAvailability("unavailable"),
    ),
    "Unavailable",
  );
});

test("embedding metrics distinguish real zeroes, nulls, unavailable data, and coverage", () => {
  const available = presentation.dataAvailability("connected");
  const unavailable = presentation.dataAvailability("unavailable");

  assert.equal(presentation.displayMetric(0, available), 0);
  assert.equal(presentation.displayMetric(null, available), "Unavailable");
  assert.equal(presentation.displayMetric(null, unavailable), "Unavailable");
  assert.equal(presentation.embeddingCoverageLabel(100, 4, available), "100.00%");
  assert.equal(presentation.embeddingCoverageLabel(0, 3, available), "0.00%");
  assert.equal(presentation.embeddingCoverageLabel(null, 0, available), "Not applicable");
  assert.equal(presentation.embeddingCoverageLabel(null, null, unavailable), "Unavailable");
  assert.equal(
    presentation.observedEmbeddingValuesLabel(["intfloat/model", "fixture/model"], available),
    "intfloat/model, fixture/model",
  );
  assert.equal(presentation.observedEmbeddingValuesLabel([], available), "Not recorded");
  assert.equal(presentation.observedEmbeddingValuesLabel(null, unavailable), "Unavailable");
});

test("crawl failures use a general failure-reason label", () => {
  assert.equal(presentation.crawlFailureSummaryLabel(0), "No failure reasons recorded.");
  assert.equal(presentation.crawlFailureSummaryLabel(1), "Failure reason");
  assert.equal(presentation.crawlFailureSummaryLabel(3), "Failure reasons");
});

test("unrecorded indexing timestamps remain explicitly unavailable", () => {
  assert.equal(
    presentation.recordedTimestampLabel(null, () => assert.fail("no timestamp to format")),
    "Not recorded",
  );
  assert.equal(
    presentation.recordedTimestampLabel(
      "2026-01-02T03:04:05Z",
      (timestamp) => `formatted ${timestamp}`,
    ),
    "formatted 2026-01-02T03:04:05Z",
  );
});

test("missing admin-refresh indexing history remains explicitly unrecorded", () => {
  assert.equal(
    presentation.recordedTimestampLabel(null, () => assert.fail("no timestamp to format")),
    "Not recorded",
  );
});

test("PostgreSQL monitoring statuses never turn unavailable values into zero", () => {
  const cases = [
    ["not_configured", "unavailable", "not_configured"],
    ["disconnected", "unavailable", "not_connected"],
    ["connected", "unavailable", "unavailable"],
    ["connected", "schema_error", "error"],
    ["connected", "query_error", "error"],
    ["connected", "available", "available"],
  ];
  for (const [connection, metrics, expected] of cases) {
    const state = presentation.postgresqlMetricsAvailability(connection, metrics);
    assert.equal(state, expected);
    if (expected !== "available") {
      assert.equal(presentation.displayMetric(null, state), presentation.availabilityLabel(state));
    }
  }
  const available = presentation.postgresqlMetricsAvailability("connected", "available");
  assert.equal(presentation.displayMetric(0, available), 0);
  assert.equal(presentation.displayMetric(null, available), "Unavailable");
  assert.equal(presentation.embeddingCoverageLabel(0, 5, available), "0.00%");
  assert.equal(presentation.observedEmbeddingValuesLabel(["fixture/model"], available), "fixture/model");
  assert.equal(presentation.observedEmbeddingValuesLabel([384], available), "384");
});

test("PostgreSQL schema and query failures receive clear non-sensitive labels", () => {
  assert.equal(presentation.postgresqlMetricsStatusLabel("schema_error"), "Schema unavailable");
  assert.equal(presentation.postgresqlMetricsStatusLabel("query_error"), "Monitoring query failed");
});
