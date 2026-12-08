import assert from "node:assert/strict";
import { test } from "bun:test";
import { keepPreviousSearchAnswer } from "@/lib/search-request";

test("only a waiting, nonempty search can keep the previous answer, and only in its scope", () => {
  const waiting = { scope: "viewer:business:bandeja", query: "café", pending: true };
  const previous = { scope: waiting.scope, value: ["document:1"] };

  assert.deepEqual(keepPreviousSearchAnswer(waiting, previous), ["document:1"]);
  assert.equal(keepPreviousSearchAnswer(waiting, { ...previous, value: null }), null, "the unfiltered list is also an answer");
  assert.equal(keepPreviousSearchAnswer(waiting, undefined), undefined);
  assert.equal(keepPreviousSearchAnswer({ ...waiting, scope: "viewer:other-business:bandeja" }, previous), undefined);
  assert.equal(keepPreviousSearchAnswer({ ...waiting, scope: "viewer:business:registros" }, previous), undefined);
  assert.equal(keepPreviousSearchAnswer({ ...waiting, query: "" }, previous), undefined);
  assert.equal(keepPreviousSearchAnswer({ ...waiting, pending: false }, previous), undefined);
});
