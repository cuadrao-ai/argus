import { expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { clearToasts, runToastAction } from "../components/business-app/foundation/toasts";
import { retryUndo, showGone, showRepeatedToast, showPurged } from "../components/business-app/foundation/toast-outcomes";

test("uncertain undo retries reuse the key; a definite refusal gets a fresh one", async () => {
  const keys: string[] = [];
  const undo = retryUndo(async (key) => {
    keys.push(key);
    if (keys.length === 1) throw new TypeError("Connection lost");
    if (keys.length === 2) throw { status: 500 };
    if (keys.length === 3) throw { status: 409 };
  });
  for (let index = 0; index < 3; index++) await expect(undo()).rejects.toBeDefined();
  await undo();
  expect(keys.slice(0, 3)).toEqual([keys[0], keys[0], keys[0]]);
  expect(keys[3]).not.toBe(keys[0]);
});

test("gone only speaks for a matching deleted read or a terminal server answer", () => {
  const t = ((key: string) => key) as import("i18next").TFunction;
  for (const error of [{ status: 200 }, { status: 503 }, new TypeError(), { status: 404, code: "business_unavailable" }, { code: "document_busy" }]) {
    expect(showGone(t, "document", { error })).toBe(false);
  }
  expect(showGone(t, "document", { document: { draft_id: "a", deleted: true }, draftId: "b" })).toBe(false);
  expect(showGone(t, "document", { document: { draft_id: "a", deleted: false }, draftId: "a" })).toBe(false);
  expect(showGone(t, "document", { document: { draft_id: "a", deleted: true }, draftId: "a" })).toBe(true);
  expect(showGone(t, "expense", { error: { status: 404 } })).toBe(true);
  expect(showGone(t, "file", { error: { code: "held_file_already_assigned" } })).toBe(true);
  expect(showGone(t, "file", { error: { code: "held_file_unavailable" } })).toBe(true);
  expect(showGone(t, "file", { error: { code: "document_busy" } })).toBe(false);
  clearToasts();
});

test("only toast outcomes can speak gone, never from a report list", () => {
  for (const file of new Bun.Glob("{app,components,lib}/**/*.{ts,tsx}").scanSync({ cwd: new URL("../", import.meta.url).pathname })) {
    const source = readFileSync(new URL(`../${file}`, import.meta.url), "utf8");
    if (!file.endsWith("/foundation/toast-outcomes.ts")) {
      expect(source.includes("business.review.gone") || source.includes("business.expenses.gone") ||
        source.includes("business.email.not_found") || source.includes("settings.whatsapp.held.gone")).toBe(false);
    }
    if (file.includes("/transacciones/") || file.endsWith("business-reporting-wire.ts")) expect(source.includes("showGone")).toBe(false);
    if (!file.includes("/foundation/")) expect(source.includes("dismissToast")).toBe(false);
  }
});


test("each repeated result replaces its own card and acts on the latest subject only", () => {
  const acted: string[] = [];
  const result = (id: string) => ({ kind: "success" as const, text: "Eliminado.", scope: "test", action: { label: "Deshacer", run: () => { acted.push(id); } } });
  const old = showRepeatedToast("record-delete", result("old"));
  const other = showRepeatedToast("duplicate-delete", result("other"));
  const latest = showRepeatedToast("record-delete", result("latest"));
  expect(latest).toBe(old);
  expect(other).not.toBe(latest);
  runToastAction(latest);
  runToastAction(other);
  expect(acted).toEqual(["latest", "other"]);
  clearToasts();
});

test.each(["record-delete", "duplicate-delete", "view-delete"] as const)(
  "%s replaces the visible Undo error and retry with its next result",
  (kind) => {
    const t = ((key: string) => key) as import("i18next").TFunction;
    const acted: string[] = [];
    let offered: number | undefined;
    const original = showRepeatedToast(kind, result => {
      const fail = () => { offered = result.undoFailed(t, "visit", fail); };
      return { kind: "success", text: "old", scope: "visit", action: { label: "Undo", run: fail } };
    });
    runToastAction(original);
    if (offered === undefined) throw new Error("Undo did not show a failure");
    const firstFailure = offered;
    runToastAction(firstFailure);
    expect(offered).not.toBe(firstFailure);
    const failure = offered;
    const newest = showRepeatedToast(kind, { kind: "success", text: "new", scope: "visit", action: { label: "Undo", run: () => { acted.push("new"); } } });
    expect(newest).toBe(failure);
    runToastAction(newest);
    expect(acted).toEqual(["new"]);
    clearToasts();
  },
);

test("a late Undo failure never displaces a newer result in that slot", () => {
  const t = ((key: string) => key) as import("i18next").TFunction;
  let fail = () => undefined as number | undefined;
  const acted: string[] = [];
  const old = showRepeatedToast("record-delete", result => {
    fail = () => result.undoFailed(t, "visit", () => { acted.push("old"); });
    return { kind: "success", text: "old", scope: "visit", action: { label: "Undo", run: () => {} } };
  });
  runToastAction(old);
  const latest = showRepeatedToast("record-delete", { kind: "success", text: "new", scope: "visit", action: { label: "Undo", run: () => { acted.push("new"); } } });
  expect(fail()).toBeUndefined();
  runToastAction(latest);
  expect(acted).toEqual(["new"]);
  clearToasts();
});

test("repeating restore replaces the prior View action", () => {
  const acted: string[] = [];
  const show = (id: string) => showRepeatedToast("document-restore", { kind: "success", text: "Restored", scope: "visit", action: { label: "View", run: () => { acted.push(id); } } });
  const first = show("first");
  expect(show("second")).toBe(first);
  runToastAction(first);
  expect(acted).toEqual(["second"]);
  clearToasts();
});

test("purged is separate from gone and ordinary retryable failures", () => {
  const t = ((key: string) => key) as import("i18next").TFunction;
  expect(showPurged(t, { status: 404, code: "business_document_purged" })).toBe(true);
  expect(showPurged(t, { status: 404 })).toBe(false);
  expect(showPurged(t, { status: 503 })).toBe(false);
  clearToasts();
});
