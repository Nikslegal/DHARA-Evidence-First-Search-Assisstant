import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

const source = await readFile(new URL("./answerLanguage.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ES2022, target: ts.ScriptTarget.ES2022 },
}).outputText;
const moduleUrl = `data:text/javascript;base64,${Buffer.from(compiled).toString("base64")}`;
const { toRequestedLanguage } = await import(moduleUrl);

test("preserves all backend answer-language values independently of UI language", () => {
  for (const language of ["auto", "english", "hindi", "hinglish"]) {
    assert.equal(toRequestedLanguage(language), language);
  }
});
