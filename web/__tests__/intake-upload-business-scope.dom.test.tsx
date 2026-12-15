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

for (const [outcome, refusal, words] of [
  ["saves with no Undo", null, null],
  ["shows the page limit", "document_page_limit", "El documento tiene demasiadas páginas"],
  ["says a file the Business already holds was already saved", "business_parts_file_already_linked", "Ya estaba guardado."],
] as const) test(`the part-only upload ${outcome}`, async () => {
  const sent: string[] = [];
  page = await mountIntakeWorkspace([ownSpace, clientSpace], [], async (draft, file) => {
    sent.push(draft, file.name);
    if (refusal) throw Object.assign(new Error("Refused"), { status: 422, code: refusal });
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
  if (words) assert.equal(page.dialog()?.querySelector('[role="alert"]')?.textContent, words);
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


test("a joined record whose one read failed offers Leer de nuevo in place of Aceptar, and asks the server for that read", async () => {
  const { createDossierFixtures, dossierFixtureIds } = await import("@/components/business-app/dossier-fixtures");
  const original = await createDossierFixtures([{ id: "caja", nickname: "Caja", type: "cash", currency: "DOP" }]).dossier(dossierFixtureIds.ready);
  const part = (receipt_id: string, read_state: "read" | "cant_read", retry_available: boolean) => ({
    receipt_id, filename: `${receipt_id}.png`, size_bytes: 1024, display_fields: receipt_id === "first" ? ["channel", "filename"] as const : ["filename"] as const,
    channel: "web" as const, sent_by: null, read_state, retry_available, media_type: "image/png", received_at: "2026-12-09T10:00:00Z",
  });
  let landed = false;
  const asked: string[] = [];
  page = await mountIntakeWorkspace([ownSpace, clientSpace], [], async () => { throw new Error("no part is added here"); },
    async draft_id => ({ ...original, draft_id, parts: [part("first", "read", false), part("second", landed ? "read" : "cant_read", !landed)] }),
    async id => { asked.push(id); landed = true; return {} as never; });
  const retry = () => document.querySelector<HTMLButtonElement>('[data-testid="receipt-part-retry"]');
  const accept = () => [...document.querySelectorAll<HTMLButtonElement>("button")].filter(button => button.textContent?.startsWith("Aceptar"));
  const notice = () => document.querySelector('[data-testid="receipt-part-notice"]')?.textContent ?? null;
  for (let i = 0; i < 40 && !retry(); i += 1) await page.settle();
  assert.equal(retry()?.textContent, "Leer de nuevo");
  assert.equal(notice(), "No pudimos leer la parte nueva · Nada cambió.");
  assert.equal(accept().length, 0, "the record is not accepted on a reading that is not its own");
  const { act } = await import("react");
  const shortcut = document.querySelector<HTMLButtonElement>('[data-testid="test-approve-shortcut"]')!;
  await act(async () => shortcut.click());
  assert.equal(shortcut.dataset.ran, "false", "nor by the approval shortcut");
  await act(async () => retry()!.click());
  for (let i = 0; i < 40 && retry(); i += 1) await page.settle();
  assert.deepEqual(asked, ["second"]);
  assert.equal(notice(), null);
  assert.equal(accept().length > 0, true);
});

test("a saved part refreshes the already open dossier once and shows both originals", async () => {
  const { createDossierFixtures, dossierFixtureIds } = await import("@/components/business-app/dossier-fixtures");
  const original = await createDossierFixtures([{ id: "caja", nickname: "Caja", type: "cash", currency: "DOP" }]).dossier(dossierFixtureIds.ready);
  const parts = ["first", "second"].map(receipt_id => ({
    receipt_id, filename: `${receipt_id}.png`, size_bytes: 1024,
    display_fields: receipt_id === "first" ? ["channel", "sent_by", "filename", "size_bytes"] as const : ["filename"] as const,
    channel: "web" as const, sent_by: null, read_state: "read" as const, media_type: "image/png", received_at: "2026-12-09T10:00:00Z",
  }));
  let version = 1;
  const reads: number[] = [];
  page = await mountIntakeWorkspace([ownSpace, clientSpace], [], async (draft_id) => {
    version = 2;
    return { draft_id, receipt_id: "second", version };
  }, async draft_id => {
    reads.push(version);
    return { ...original, draft_id, version, parts: parts.slice(0, version) };
  });
  assert.deepEqual(reads, [1]);
  assert.equal(document.querySelectorAll('[data-testid="dossier-document-parts"]').length, 0);
  await page.openPart();
  await page.pickFile("segunda.png");
  assert.deepEqual(reads, [1, 2]);
  assert.deepEqual([...document.querySelectorAll('[data-testid="dossier-document-parts"] > div > p')].map(node => node.textContent),
    ["Parte 1 · Carga web", "Parte 2 · Carga web"]);
});

for (const retryFails of [false, true]) test(`the open dossier follows its changed row and retries the preview once even if that retry ${retryFails ? "fails" : "succeeds"}`, async () => {
  const { act } = await import("react");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const { createDossierFixtures, dossierFixtureIds } = await import("@/components/business-app/dossier-fixtures");
  const { clearReceiptPreviews } = await import("@/lib/receipt-preview-cache");
  clearReceiptPreviews();
  const fixture = createFixtureBusinessDataSource();
  const row = await fixture.receipt("rcpt-ferreteria");
  const activity = (await fixture.receiptPage!("inbox")).activity;
  const original = await createDossierFixtures([{ id: "caja", nickname: "Caja", type: "cash", currency: "DOP" }]).dossier(dossierFixtureIds.fiscalAttached);
  const originalSource = original.sources.find(item => item.kind === "attachment")!;
  const ids = [originalSource.connection_id, "new-part"];
  const parts = (reading: boolean) => ids.map((receipt_id, index) => ({
    receipt_id, filename: `part-${index}.png`, size_bytes: 1024, display_fields: ["filename"] as const,
    channel: "web" as const, sent_by: null, read_state: index && reading ? "reading" as const : "read" as const,
    media_type: "image/png", received_at: "2026-12-09T10:00:00Z",
  }));
  const secondSource = { ...originalSource, id: "new-source", connection_id: ids[1], preview_media_type: "image/png" };
  type Page = Awaited<ReturnType<NonNullable<import("@/components/business-app/business-data").BusinessDataSource["receiptChanges"]>>>;
  const checked: ((page: Page) => void)[] = [];
  const reads: number[] = [];
  const previews: string[] = [];
  const uploads: string[] = [];
  let version = 1;
  const inbox = (draftVersion: number, listVersion = draftVersion): NonNullable<Page> => ({
    items: [{ ...row, bandeja_group: { group: draftVersion === 2 ? "reading" : "attention", reason: null, label: null, draft_id: "draft-parts", version: draftVersion } }],
    activity: activity!, version: String(listVersion),
  });
  page = await mountIntakeWorkspace([ownSpace, clientSpace], [], async draft_id => {
    uploads.push(draft_id);
    version = 2;
    return { draft_id, receipt_id: ids[1], version };
  }, async draft_id => {
    reads.push(version);
    return {
      ...original, draft_id, version,
      sources: version === 1 ? original.sources : [...original.sources, secondSource],
      retained_source_ids: version === 1 ? original.retained_source_ids : [...original.retained_source_ids, secondSource.id],
      parts: version === 1 ? [] : parts(version === 2),
    };
  }, undefined, {
    mode: "live", receiptPage: async () => inbox(1),
    receiptChanges: (_known, signal) => new Promise((resolve, reject) => {
      checked.push(resolve);
      signal?.addEventListener("abort", () => {
        const at = checked.indexOf(resolve);
        if (at !== -1) checked.splice(at, 1);
        reject(signal.reason);
      }, { once: true });
    }),
    receiptSource: async id => {
      previews.push(id);
      if (id === ids[1] && (version === 2 || retryFails)) throw Object.assign(new Error("Preview pending"), { status: 503 });
      return new Blob(["image"], { type: "image/png" });
    },
  });
  const settle = async (done: () => boolean) => {
    for (let i = 0; i < 20 && !done(); i++) await page!.settle();
  };
  const check = async (answer: Page) => {
    if (!checked.length) await act(async () => window.dispatchEvent(new Event("focus")));
    assert.equal(checked.length, 1);
    await act(async () => checked.shift()!(answer));
  };
  const notice = () => document.querySelector('[data-testid="receipt-part-notice"]')?.textContent ?? null;
  const failures = () => document.querySelectorAll('[data-testid="dossier-document-parts"] [role="alert"]').length;

  await settle(() => previews.length === 1);
  assert.deepEqual(reads, [1]);
  await page.openPart();
  await page.pickFile("segunda.png");
  assert.deepEqual(reads, [1], "saving alone does not ask for the dossier");
  await check(inbox(2));
  await settle(() => failures() === 1);
  assert.ok(notice()?.includes("Leyendo") === true);
  assert.equal(failures(), 1);
  assert.deepEqual(reads, [1, 2]);

  await check(null);
  await check(inbox(2, 20)); // Another row changed, not this one.
  assert.deepEqual(reads, [1, 2]);
  assert.deepEqual(previews, ids);

  version = 3;
  await check(inbox(3, 21));
  await settle(() => notice() === null && previews.length === 3 && failures() === Number(retryFails));
  assert.deepEqual(reads, [1, 2, 3], "the open dossier follows the changed row");
  assert.equal(notice(), null);
  assert.equal(failures(), Number(retryFails));
  assert.deepEqual(previews, [...ids, ids[1]], "only the part that failed retries");
  const images = () => document.querySelectorAll('[data-testid="dossier-document-parts"] img').length;
  await settle(() => images() === (retryFails ? 1 : 2));
  assert.equal(images(), retryFails ? 1 : 2);
  await check(null);
  await check(inbox(3, 22));
  version = 4;
  await check(inbox(4, 23)); // A later edit to this record is outside the add-part read.
  assert.deepEqual(reads, [1, 2, 3], "following ends when the added part's read lands");
  assert.deepEqual(previews, [...ids, ids[1]]);
  assert.deepEqual(uploads, ["draft-parts"]);
});
