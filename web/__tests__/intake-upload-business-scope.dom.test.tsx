import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { clientSpace, mountIntakeWorkspace, ownSpace } from "./helpers/intake-workspace";

// The upload queue outlives Agregar and holds every Business's files. An action taken in one Business (reviewing
// what it saved, closing Agregar, picking a file) must leave another Business's files and their upload keys alone,
// or a failed upload can no longer be retried once the person returns to the Business it was picked in.
mock.module("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ push: () => undefined, replace: () => undefined }),
  usePathname: () => "/biz",
}));

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 1280, height: 900 });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
let page: Awaited<ReturnType<typeof mountIntakeWorkspace>> | null = null;
afterEach(async () => {
  await page?.unmount();
  page = null;
  (await import("@/components/business-app/foundation/toasts")).clearToasts();
  (await import("@/components/layout/overlayStack")).resetOverlayStack();
  document.body.innerHTML = "";
});
afterAll(async () => {
  await GlobalRegistrator.unregister();
});

const A = clientSpace.grant_id;
const B = ownSpace.grant_id;

test("reviewing what one Business saved keeps another Business's failed upload, which still retries with its key", async () => {
  page = await mountIntakeWorkspace([ownSpace, clientSpace], ["lost", "ok", "ok"]);
  await page.openAgregar();
  await page.pickFile("factura.png");
  assert.deepEqual(page.uploadRows(), ["failed"], "A's upload failed");
  await page.closeAgregar();

  await page.choose(B);
  await page.openAgregar();
  await page.pickFile("venta.png");
  assert.deepEqual(page.uploadRows(), ["saved"], "B lists only its own, saved upload");
  await page.reviewSaved();
  await page.settle();
  assert.ok(page.dialog() === null, "reviewing closes Agregar");
  await page.openAgregar();
  assert.deepEqual(page.uploadRows(), [], "B's reviewed upload is forgotten");
  await page.closeAgregar();

  await page.choose(A);
  await page.openAgregar();
  assert.deepEqual(page.uploadRows(), ["failed"], "back in A, the failed upload still waits for its retry");
  await page.retryFile("factura.png");
  assert.deepEqual(page.uploads, [{ key: page.uploads[0].key, grant: A }, { key: page.uploads[1].key, grant: B }, { key: page.uploads[0].key, grant: A }], "the retry repeats A's original key, to A");
  assert.deepEqual(page.uploadRows(), ["saved"]);
});

test("closing Agregar clears only the selected Business's saved files", async () => {
  page = await mountIntakeWorkspace([ownSpace, clientSpace], ["ok", "ok"]);
  await page.openAgregar();
  await page.pickFile("factura.png");
  assert.deepEqual(page.uploadRows(), ["saved"]);

  await page.choose(B);
  assert.deepEqual(page.uploadRows(), [], "B sees none of A's uploads");
  await page.pickFile("venta.png");
  assert.deepEqual(page.uploadRows(), ["saved"]);
  await page.closeAgregar();
  await page.openAgregar();
  assert.deepEqual(page.uploadRows(), [], "closing cleared B's finished upload");
  await page.closeAgregar();

  await page.choose(A);
  await page.openAgregar();
  assert.deepEqual(page.uploadRows(), ["saved"], "A's saved upload is still listed");
  assert.equal(page.review()?.textContent, "Revisar 1 documento");
  assert.equal(page.review()?.disabled, false, "A can still review it");
});

test("the same file picked in two Businesses uploads to each; one Business's copy never hides the other's", async () => {
  page = await mountIntakeWorkspace([ownSpace, clientSpace], ["lost", "ok"]);
  await page.openAgregar();
  await page.pickFile("recibo.png", 1_700_000_000_000);
  assert.deepEqual(page.uploadRows(), ["failed"]);
  await page.closeAgregar();

  await page.choose(B);
  await page.openAgregar();
  await page.pickFile("recibo.png", 1_700_000_000_000);
  assert.deepEqual(page.uploads.map((upload) => upload.grant), [A, B], "B's copy is uploaded to B");
  assert.deepEqual(page.uploadRows(), ["saved"]);
});

for (const refused of [false, true]) test(`the part-only upload ${refused ? "shows the page limit" : "saves with no Undo"}`, async () => {
  const sent: string[] = [];
  page = await mountIntakeWorkspace([ownSpace, clientSpace], [], async (draft, file) => {
    sent.push(draft, file.name);
    if (refused) throw Object.assign(new Error("Too many pages"), { status: 422, code: "document_page_limit" });
    return { draft_id: draft, receipt_id: "part", version: 2 };
  });
  await page.openPart();
  assert.equal(page.dialog()?.querySelector("h2")?.textContent, "Agregar otra parte");
  assert.equal(page.dialog()?.querySelector('[data-part-upload="true"]')?.className.includes("h-full"), true);
  assert.equal(page.dialog()?.querySelector('[data-testid="intake-options"], [data-testid="intake-document-type"]') === null, true);
  assert.equal(page.dialog()?.querySelector<HTMLInputElement>('input[type=file]')?.multiple, false);
  await page.pickFile("segunda.png");
  assert.deepEqual(sent, ["draft-parts", "segunda.png"]);
  assert.equal(page.uploads.length, 0, "no separate Bandeja upload");
  if (refused) assert.equal(page.dialog()?.querySelector('[role="alert"]')?.textContent, "El documento tiene demasiadas páginas");
  else {
    assert.equal(page.dialog() === null, true);
    assert.equal(document.querySelector('[data-testid="part-test-toast"]')?.textContent, "Parte agregada.");
  }
});

test("the part panel uses the server's narrow chooser and existing unsupported-file words", async () => {
  page = await mountIntakeWorkspace([ownSpace, clientSpace], [], async () => {
    throw Object.assign(new Error("Unsupported media type"), { status: 415, code: "unsupported_media_type" });
  });
  await page.openPart();
  const file = () => page?.dialog()?.querySelector<HTMLInputElement>('input[type="file"]:not([capture])');
  assert.equal(file()?.accept, "application/pdf,.pdf,image/jpeg,.jpg,.jpeg,image/png,.png");
  assert.ok(page.dialog()?.textContent?.includes("PDF, JPG, PNG · hasta 10 MB cada uno") === true);
  await page.pickFile("parte.png");
  assert.ok(page.dialog()?.textContent?.includes("Este archivo no es compatible. Prueba con PDF, JPG, PNG.") === true);
  await page.closeAgregar();
  await page.openAgregar();
  assert.ok(file()?.accept.includes("text/plain") === true, "regular upload still offers the fixture's extra MIME type");
});
