import assert from "node:assert/strict";
import test from "node:test";
import { readFile } from "node:fs/promises";
import ts from "typescript";

const source = await readFile(new URL("./hashNavigation.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ES2022, target: ts.ScriptTarget.ES2022 },
}).outputText;
const moduleUrl = `data:text/javascript;base64,${Buffer.from(compiled).toString("base64")}`;
const navigation = await import(moduleUrl);

test("hash navigation selects admin or chat routes", () => {
  assert.equal(navigation.routeFromHash("#/admin"), "admin");
  assert.equal(navigation.routeFromHash(""), "chat");
  assert.equal(navigation.routeFromHash("#/chat"), "chat");
});
