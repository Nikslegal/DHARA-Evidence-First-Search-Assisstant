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
  assert.equal(presentation.dashboardState(false, "", true), "success");
  assert.equal(presentation.dashboardState(false, "", false), "empty");
});

test("successful and empty fixture shape detection", () => {
  const empty = {
    total_documents: 0,
    total_chunks: 0,
    crawl: { total_discovered_urls: 0 },
    index: { documents_scanned: 0, total_chunks: 0 },
  };
  const live = { ...empty, total_documents: 3, total_chunks: 12 };
  assert.equal(presentation.isEmptyOverview(empty), true);
  assert.equal(presentation.isEmptyOverview(live), false);
});
