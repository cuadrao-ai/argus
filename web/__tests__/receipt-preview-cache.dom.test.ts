import assert from "node:assert/strict";
import { afterAll, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";

beforeAll(() => GlobalRegistrator.register({ url: "http://localhost/biz" }));
afterAll(async () => { await GlobalRegistrator.unregister(); });

let visit = 0;
/** A page load: the preview memory starts empty; the browser session is the one the cache reads. */
async function openPage() {
  visit += 1;
  const auth = await import("@/lib/browser-auth-generation");
  const previews: typeof import("@/lib/receipt-preview-cache") = await import(`../lib/receipt-preview-cache.ts?visit=${visit}`);
  return { ...auth, ...previews };
}

function downloads() {
  const asked: string[] = [];
  const download = (key: string, fail = false) => () => {
    asked.push(key);
    return fail ? Promise.reject(new Error("offline")) : Promise.resolve(new Blob([key], { type: "image/png" }));
  };
  return { asked, download };
}

test("a preview is downloaded once and drawn from memory after that, also while the first download runs", async () => {
  const page = await openPage();
  const { asked, download } = downloads();
  const first = page.loadReceiptPreview("a", download("a"));
  const joined = page.loadReceiptPreview("a", download("a"));
  assert.equal(page.keptReceiptPreview("a"), undefined, "nothing is drawn before the bytes land");
  const [one, two] = await Promise.all([first, joined]);
  assert.equal(one, two);
  assert.deepEqual(asked, ["a"]);
  assert.match(page.keptReceiptPreview("a")!.url, /^data:image\/png;base64,/);
  await page.loadReceiptPreview("a", download("a"));
  assert.deepEqual(asked, ["a"], "a kept preview asks the server for nothing");
});

test("a failed download is not kept, so the next ask tries again; Reintentar forgets a kept one", async () => {
  const page = await openPage();
  const { asked, download } = downloads();
  await assert.rejects(page.loadReceiptPreview("a", download("a", true)));
  assert.equal(page.keptReceiptPreview("a"), undefined);
  await page.loadReceiptPreview("a", download("a"));
  page.forgetReceiptPreview("a");
  await page.loadReceiptPreview("a", download("a"));
  assert.deepEqual(asked, ["a", "a", "a"]);
});

test("memory holds at most the limit, dropping the preview used longest ago", async () => {
  const page = await openPage();
  const { download } = downloads();
  for (let index = 0; index < page.RECEIPT_PREVIEW_LIMIT; index += 1) await page.loadReceiptPreview(`r${index}`, download(`r${index}`));
  assert.ok(page.keptReceiptPreview("r0"), "the oldest is used again, so it is now the newest");
  await page.loadReceiptPreview("extra", download("extra"));
  assert.ok(page.keptReceiptPreview("r0"));
  assert.equal(page.keptReceiptPreview("r1"), undefined, "the one used longest ago went");
  assert.ok(page.keptReceiptPreview("extra"));
});

test("memory holds at most the byte limit, keeping the newest preview however large", async () => {
  const page = await openPage();
  const half = new Uint8Array(page.RECEIPT_PREVIEW_BYTES / 2 + 1);
  await page.loadReceiptPreview("first", () => Promise.resolve(new Blob([half], { type: "image/png" })));
  await page.loadReceiptPreview("second", () => Promise.resolve(new Blob([half], { type: "image/png" })));
  assert.equal(page.keptReceiptPreview("first"), undefined, "the older one went once both passed the limit");
  assert.ok(page.keptReceiptPreview("second"));
});

test("a new browser session keeps no one's previews, also one whose download ends after the change", async () => {
  const page = await openPage();
  const { download } = downloads();
  await page.loadReceiptPreview("a", download("a"));
  let finish: (blob: Blob) => void = () => undefined;
  const late = page.loadReceiptPreview("late", () => new Promise<Blob>((resolve) => { finish = resolve; }));
  page.invalidateBrowserAuth();
  assert.equal(page.keptReceiptPreview("a"), undefined);
  finish(new Blob(["late"], { type: "image/png" }));
  await late;
  assert.equal(page.keptReceiptPreview("late"), undefined);
});

// The module the app shares, which setup.ts resets. Runs twice so that, in
// either order, one run is the test after a download that never ended.
test.each(["one", "another"])("%s test starts with no receipt preview kept, not even one still downloading", async () => {
  const { loadReceiptPreview } = await import("@/lib/receipt-preview-cache");
  let asked = 0;
  const never = () => { asked += 1; return new Promise<Blob>(() => undefined); };
  void loadReceiptPreview("left-running", never);
  void loadReceiptPreview("left-running", never);
  assert.equal(asked, 1, "the first ask downloads, the second joins it, and no earlier test's download answers");
});
