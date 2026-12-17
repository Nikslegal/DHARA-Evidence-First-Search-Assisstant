import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

const source = await readFile(new URL("./speechRecognition.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ES2022, target: ts.ScriptTarget.ES2022 },
}).outputText;
const moduleUrl = `data:text/javascript;base64,${Buffer.from(compiled).toString("base64")}`;
const voice = await import(moduleUrl);

function result(transcript, isFinal = true) {
  return { isFinal, 0: { transcript } };
}

function resultList(...results) {
  return { length: results.length, ...Object.fromEntries(results.map((item, index) => [index, item])) };
}

test("cancellation detaches handlers, aborts recognition, and restores the original draft", () => {
  let aborted = 0;
  const recognition = {
    onstart: () => {}, onresult: () => {}, onerror: () => {}, onend: () => {},
    abort: () => { aborted += 1; }, stop: () => assert.fail("abort should be preferred"),
  };

  const restored = voice.cancelRecognition(recognition, "existing draft");

  assert.equal(restored, "existing draft");
  assert.equal(aborted, 1);
  assert.equal(recognition.onstart, null);
  assert.equal(recognition.onresult, null);
  assert.equal(recognition.onerror, null);
  assert.equal(recognition.onend, null);
});

test("browser permission and recognition errors map to distinct states", () => {
  assert.equal(voice.speechErrorState("not-allowed"), "denied");
  assert.equal(voice.speechErrorState("service-not-allowed"), "denied");
  assert.equal(voice.speechErrorState("no-speech"), "noSpeech");
  assert.equal(voice.speechErrorState("network"), "error");
});

test("empty final transcripts stay empty and stopping without speech reports noSpeech", () => {
  const buffer = new voice.SpeechTranscriptBuffer();
  assert.equal(buffer.update({ results: resultList(result("temporary", false)) }), "temporary");
  assert.equal(buffer.update({ results: resultList(result("", true)) }), "");
  assert.equal(voice.voiceStateAfterEnd("processing", false, true), "noSpeech");
  assert.equal(voice.mergeTranscript("original", "  "), "original");
});

test("interim segments are replaced by final text without duplication", () => {
  const buffer = new voice.SpeechTranscriptBuffer();
  assert.equal(buffer.update({ results: resultList(result("balance", false)) }), "balance");
  assert.equal(buffer.update({ results: resultList(result("balance amount", false)) }), "balance amount");
  assert.equal(buffer.update({ results: resultList(result("balance amount", true)) }), "balance amount");
});

test("each recording gets an independent transcript buffer", () => {
  const firstRecording = new voice.SpeechTranscriptBuffer();
  const secondRecording = new voice.SpeechTranscriptBuffer();
  assert.equal(firstRecording.update({ results: resultList(result("first question")) }), "first question");
  assert.equal(secondRecording.transcript, "");
  assert.equal(secondRecording.update({ results: resultList(result("second question")) }), "second question");
});
