import assert from "node:assert/strict";
import { afterEach, test } from "bun:test";
import type { SavedInvoice } from "@/lib/business-invoices-api";
import { another, sentInvoice } from "./fixtures/business-invoice-fixture";
import { EDITOR, READER, heardAs, held, mount, refusal, registerEmitirPage, type Page } from "./fixtures/invoice-emitir-page";

await registerEmitirPage();

const FILE_FAILED = "No pudimos descargar el archivo.", PHONE = 390;
const missing = () => refusal(409, "invoice_artifact_unavailable");
const refused = (reason: string) => Promise.reject(new DOMException("synthetic", reason));
const fileReads = (page: Page) => page.calls.filter(call => call.route === "file");
const cuts = (page: Page) => fileReads(page).map(call => call.cut());
const menu = () => [...document.querySelectorAll('[role="menu"]:not([hidden]) [role="menuitem"]')].map(row => row.textContent);
const busy = (page: Page, name: string) => page.buttons(name).map(button => button.getAttribute("aria-busy"));
const fromMenu = async (page: Page, name: string) => { await page.click("Más"); await page.click(name); };
const close = (page: Page) => page.click("Cerrar");

let tapping = false;
/** What runs before the tap ends is all that a phone lets a tap do. */
async function tap(page: Page, name: string) {
  const [button] = page.buttons(name); assert.ok(button, `missing button ${name}`);
  await page.act(async () => { tapping = true; button.click(); tapping = false; });
  await page.settle();
}
type Shared = { name: string; type: string; text: string; inTheTap: boolean };
/** A phone whose share menu takes a PDF. `ends` says how each menu ends: by default the person sends the file. */
function sharingPhone(ends: (time: number) => Promise<void> = async () => undefined) {
  const shared: Shared[] = [];
  Object.defineProperties(navigator, {
    canShare: { configurable: true, value: ({ files }: { files: File[] }) => files.every(file => file.type === "application/pdf") },
    share: { configurable: true, value: async ({ files: [file] }: { files: File[] }) => {
      const inTheTap = tapping; shared.push({ name: file.name, type: file.type, text: await file.text(), inTheTap });
      return ends(shared.length);
    } },
  });
  return shared;
}
afterEach(() => { for (const name of ["canShare", "share"]) Reflect.deleteProperty(navigator, name); });
const PDF: Shared = { name: "E320000000001.pdf", type: "application/pdf", text: "synthetic", inTheTap: true };

test("a computer opens an issued invoice with one request: the green button has the PDF, and the menu the XML", async () => {
  sharingPhone();
  const page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR }), start = page.calls.length;
  await page.openRow();
  assert.deepEqual([page.routes(start), page.green(), page.buttons("Compartir factura").length], [["read"], ["Descargar factura"], 0]);
  await page.click("Más");
  assert.deepEqual(menu(), ["Descargar XML"]);
  await page.click("Descargar XML"); await page.click("Descargar factura");
  assert.deepEqual(page.files, ["E320000000001.xml", "E320000000001.pdf"]);
});

test("a phone has the PDF before the tap, so the tap opens the share menu with it", async () => {
  const shared = sharingPhone(), page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR, width: PHONE }), start = page.calls.length;
  await page.openRow();
  assert.deepEqual(page.routes(start), ["read", "file"]);
  await tap(page, "Compartir factura"); await tap(page, "Compartir factura");
  assert.deepEqual([shared, fileReads(page).length, page.files], [[PDF, PDF], 1, []]);
});

test("the menu of a phone has both files, and the PDF is the one that is here", async () => {
  sharingPhone();
  const page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR, width: PHONE });
  await page.openRow(); await page.click("Más");
  assert.deepEqual(menu(), ["Descargar PDF", "Descargar XML"]);
  await page.click("Descargar PDF");
  assert.deepEqual([page.files, fileReads(page).length], [["E320000000001.pdf"], 1]);
  await fromMenu(page, "Descargar XML");
  assert.deepEqual([page.files, fileReads(page).length], [["E320000000001.pdf", "E320000000001.xml"], 2]);
});

test.each([["no share menu", null], ["a share menu that takes no files", () => false]] as const)("a phone with %s downloads, and reads no file before the tap", async (_, canShare) => {
  if (canShare) { sharingPhone(); Object.defineProperty(navigator, "canShare", { configurable: true, value: canShare }); }
  const page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR, width: PHONE }), start = page.calls.length;
  await page.openRow();
  assert.deepEqual([page.routes(start), page.buttons("Compartir factura").length], [["read"], 0]);
  await page.click("Más");
  assert.deepEqual(menu(), ["Descargar XML"]);
  await page.click("Más"); await page.click("Descargar factura");
  assert.deepEqual(page.files, ["E320000000001.pdf"]);
});

test("closing the share menu is no error, and the next tap opens it again", async () => {
  const shared = sharingPhone(time => time === 1 ? refused("AbortError") : Promise.resolve()), page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR, width: PHONE });
  await page.openRow(); await tap(page, "Compartir factura");
  assert.deepEqual([page.has(FILE_FAILED), page.files, busy(page, "Compartir factura")], [false, [], [null]]);
  await tap(page, "Compartir factura");
  assert.deepEqual([shared.length, fileReads(page).length], [2, 1]);
});

test("a phone that does not open its share menu gives the file as a download", async () => {
  sharingPhone(() => refused("NotAllowedError"));
  const page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR, width: PHONE });
  await page.openRow(); await tap(page, "Compartir factura");
  assert.deepEqual([page.files, page.has(FILE_FAILED)], [["E320000000001.pdf"], false]);
});

test("a tap before the PDF is here waits on the button, and shares when it comes", async () => {
  const shared = sharingPhone(), pdf = held(), page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR, width: PHONE });
  page.on("file", () => pdf.answer);
  await page.openRow();
  assert.deepEqual(busy(page, "Compartir factura"), [null], "nothing turns before the person asks");
  await tap(page, "Compartir factura"); await tap(page, "Compartir factura");
  assert.deepEqual([busy(page, "Compartir factura"), shared.length], [["true"], 0]);
  pdf.release(undefined); await page.settle();
  assert.deepEqual([busy(page, "Compartir factura"), shared, fileReads(page).length], [[null], [{ ...PDF, inTheTap: false }], 1]);
});

test("a tap that is too old when the PDF comes opens nothing and saves nothing, and the next one shares at once", async () => {
  const shared = sharingPhone(time => time === 1 ? refused("NotAllowedError") : Promise.resolve()), pdf = held(), page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR, width: PHONE });
  page.on("file", () => pdf.answer);
  await page.openRow(); await tap(page, "Compartir factura");
  pdf.release(undefined); await page.settle();
  assert.deepEqual([page.files, page.has(FILE_FAILED), busy(page, "Compartir factura")], [[], false, [null]]);
  await tap(page, "Compartir factura");
  assert.deepEqual([shared.at(-1), fileReads(page).length], [PDF, 1]);
});

test("a PDF that did not come before the tap says nothing by itself: the tap asks again, and says it when that fails too", async () => {
  const shared = sharingPhone(), page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR, width: PHONE });
  page.on("file", (_, count) => count < 2 ? missing() : undefined);
  await page.openRow();
  assert.deepEqual([page.has(FILE_FAILED), fileReads(page).length], [false, 1]);
  await tap(page, "Compartir factura");
  assert.deepEqual([heardAs(FILE_FAILED), fileReads(page).length, busy(page, "Compartir factura")], ["alert", 2, [null]]);
  await tap(page, "Compartir factura");
  assert.deepEqual([page.has(FILE_FAILED), shared.length], [false, 1]);
});

test("closing the invoice stops the PDF that nobody waits for, and a tap that waited shares nothing any more", async () => {
  const shared = sharingPhone(), pdf = held(), page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR, width: PHONE });
  page.on("file", () => pdf.answer);
  await page.openRow(); await tap(page, "Compartir factura"); await close(page);
  assert.deepEqual(cuts(page), [true]);
  pdf.release(undefined); await page.settle();
  assert.deepEqual([shared, page.files, page.has(FILE_FAILED)], [[], [], false]);
  page.on("file", () => undefined);
  await page.openRow();
  assert.deepEqual([busy(page, "Compartir factura"), cuts(page)], [[null], [true, false]]);
});

test("a phone that turns, or that opens the same invoice again, reads its PDF no second time", async () => {
  const shared = sharingPhone(), page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR, width: PHONE });
  await page.openRow();
  for (const width of [844, PHONE]) await page.act(async () => page.resize(width));
  await close(page); await page.openRow(); await tap(page, "Compartir factura");
  assert.deepEqual([fileReads(page).length, shared], [1, [PDF]]);
});

test("a phone that turns while a tap waits for the PDF shows no failure, and downloads from then on", async () => {
  const shared = sharingPhone(), pdf = held(), page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR, width: PHONE });
  page.on("file", (_, count) => count === 0 ? pdf.answer : undefined);
  await page.openRow(); await tap(page, "Compartir factura");
  await page.act(async () => page.resize(844)); pdf.release(undefined); await page.settle();
  assert.deepEqual([cuts(page), page.has(FILE_FAILED), busy(page, "Descargar factura")], [[true], false, [null]]);
  await page.click("Descargar factura");
  assert.deepEqual([page.files, shared], [["E320000000001.pdf"], []]);
});

test("an invoice whose files come while it is open on a phone reads its PDF then", async () => {
  const shared = sharingPhone(), page = await mount({ record: sentInvoice("waiting"), permissions: EDITOR, width: PHONE });
  await page.openRow();
  assert.equal(fileReads(page).length, 0);
  page.server.record = sentInvoice("accepted"); await page.pass(5);
  assert.equal(fileReads(page).length, 1);
  await tap(page, "Compartir factura");
  assert.deepEqual(shared, [PDF]);
});

test("a person who may not download asks for no file, and has no button for it", async () => {
  sharingPhone();
  const page = await mount({ record: sentInvoice("accepted"), permissions: READER, width: PHONE }), start = page.calls.length;
  await page.openRow();
  assert.deepEqual([page.routes(start), page.buttons("Más").length, page.buttons("Compartir factura").length], [["read"], 0, 0]);
});

test.each([[403, "business_permission_denied"], [401, "session_expired"]] as const)("a file refused with %i because the access is gone leaves only the line that says so", async (status, code) => {
  const page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR });
  await page.openRow();
  page.on("file", () => refusal(status, code));
  await page.click("Descargar factura");
  assert.deepEqual([document.querySelector('[role="alert"]')?.textContent, page.badge(), page.has(FILE_FAILED)], ["No tienes acceso a esta función.", null, false]);
});

test("a file that is not here yet says so, and an Editor downloads by the invoice", async () => {
  const page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR });
  await page.openRow();
  page.on("file", missing);
  await page.click("Descargar factura");
  assert.ok(page.has("No pudimos descargar el archivo. Revisa tu acceso e inténtalo de nuevo."));
  assert.equal(page.routes().at(-1), "file");
});

test("XML and PDF asked one after the other both arrive, each named after the number of the invoice", async () => {
  const page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR });
  await page.openRow();
  const files = { xml: held(), pdf: held() };
  page.on("file", (_, __, path) => files[path.endsWith("/pdf") ? "pdf" : "xml"].answer);
  await fromMenu(page, "Descargar XML"); await page.click("Descargar factura");
  files.xml.release(undefined); files.pdf.release(undefined); await page.settle();
  assert.deepEqual([...page.files].sort(), ["E320000000001.pdf", "E320000000001.xml"]);
  assert.equal(page.has(FILE_FAILED), false);
});

async function twoIssued() {
  const second: SavedInvoice = another(sentInvoice("accepted", { number: "E320000000002" }), 9);
  const page = await mount({ record: sentInvoice("accepted"), others: [second], permissions: EDITOR });
  const row = (index: number) => page.act(async () => document.querySelectorAll<HTMLButtonElement>("tbody tr td:first-child button")[index].click());
  return { page, second, row, open: async (index: number) => { await row(index); await page.settle(); } };
}

test("a file that fails says so on its own invoice, never on another that is open by then, and only until the invoice opens again", async () => {
  const { page, open } = await twoIssued();
  await open(0);
  const file = held(); page.on("file", () => file.answer);
  await page.click("Descargar factura");
  await open(1);
  file.release(missing()); await page.settle();
  assert.deepEqual([page.title(), page.has(FILE_FAILED), document.querySelector('[data-testid="invoice-record"] [role="status"]') === null], ["E320000000002", false, true], "the other invoice says nothing, and has no empty place for it");
  page.on("file", missing);
  await page.click("Descargar factura");
  assert.equal(heardAs(FILE_FAILED), "alert", "its own file that fails says so, as an alert");
  await open(0);
  assert.deepEqual([page.title(), page.has(FILE_FAILED)], ["E320000000001", false]);
  await open(1);
  assert.deepEqual([page.title(), page.has(FILE_FAILED)], ["E320000000002", false], "the line was for that visit");
});

test("another row that opens beside the list takes the focus to its own invoice", async () => {
  const { page } = await twoIssued();
  const press = async (index: number) => { const row = document.querySelectorAll<HTMLButtonElement>("tbody tr td:first-child button")[index]; await page.act(async () => { row.focus(); row.click(); }); await page.settle(); };
  for (const [index, number] of ["E320000000001", "E320000000002"].entries()) {
    await press(index);
    assert.deepEqual([page.title(), page.focused()], [number, "Emitida"]);
  }
});

test("the line of a failed file goes when the file is asked again", async () => {
  const page = await mount({ record: sentInvoice("accepted"), permissions: EDITOR });
  await page.openRow();
  page.on("file", (_, count) => count === 0 ? missing() : undefined);
  await page.click("Descargar factura");
  assert.ok(page.has(FILE_FAILED));
  await page.click("Descargar factura");
  assert.deepEqual([page.has(FILE_FAILED), page.files], [false, ["E320000000001.pdf"]]);
});

test("the same file asked on one invoice and then on another arrives for both, and each button waits for its own", async () => {
  const { page, open } = await twoIssued();
  await open(0);
  const files = [held(), held()]; page.on("file", (_, count) => files[count].answer);
  await page.click("Descargar factura");
  assert.deepEqual(busy(page, "Descargar factura"), ["true"]);
  await open(1);
  assert.deepEqual(busy(page, "Descargar factura"), [null]);
  await page.click("Descargar factura");
  assert.deepEqual(cuts(page), [false, false], "the second invoice does not stop the file of the first");
  files[0].release(undefined); files[1].release(undefined); await page.settle();
  assert.deepEqual([[...page.files].sort(), busy(page, "Descargar factura")], [["E320000000001.pdf", "E320000000002.pdf"], [null]]);
});

test("a file that is on its way is not asked again, so one file arrives", async () => {
  const { page, open } = await twoIssued();
  await open(0);
  const files = { xml: held(), pdf: held() };
  page.on("file", (_, __, path) => files[path.endsWith("/pdf") ? "pdf" : "xml"].answer);
  await page.click("Descargar factura"); await page.click("Descargar factura");
  await fromMenu(page, "Descargar XML"); await fromMenu(page, "Descargar XML");
  assert.equal(fileReads(page).length, 2);
  files.pdf.release(undefined); files.xml.release(undefined); await page.settle();
  assert.deepEqual([...page.files].sort(), ["E320000000001.pdf", "E320000000001.xml"]);
});

test("a download never ends the read of the invoice that is opening, and that read never ends the download", async () => {
  const { page, second, open, row } = await twoIssued();
  await open(0);
  const read = held(), file = held();
  page.on("read", () => read.answer); page.on("file", () => file.answer);
  await row(1);
  await page.click("Descargar factura");
  assert.deepEqual([page.calls.findLast(call => call.route === "read")?.cut(), cuts(page)], [false, [false]]);
  read.release(second); file.release(undefined); await page.settle();
  assert.deepEqual([page.title(), page.files], ["E320000000002", ["E320000000001.pdf"]]);
});

test("leaving the screen stops the files that are on their way", async () => {
  const { page, open } = await twoIssued();
  await open(0);
  const files = [held(), held()]; page.on("file", (_, count) => files[count].answer);
  await fromMenu(page, "Descargar XML"); await open(1); await page.click("Descargar factura");
  assert.deepEqual(cuts(page), [false, false]);
  await page.leave();
  assert.deepEqual(cuts(page), [true, true], "the file of each invoice");
});
