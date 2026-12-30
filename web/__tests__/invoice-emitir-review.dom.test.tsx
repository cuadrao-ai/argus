import assert from "node:assert/strict";
import { test } from "bun:test";
import { reviewDigest, sentInvoice, serverCopy } from "./fixtures/business-invoice-fixture";
import { EDITOR, LINE, OWNER, SAYS, teardownWith, held, registerEmitirPage, lost, mount, movedClock, onRevisar, refusal, unmount, type Page } from "./fixtures/invoice-emitir-page";

await registerEmitirPage();

test("an Editor issues with one tap on the screen that shows what goes out, in four requests", async () => {
  const page = await mount({ entry: true, permissions: EDITOR });
  const start = page.calls.length;
  await page.openRow();
  assert.deepEqual(page.says(), SAYS.ready);
  for (const text of ["Factura de Consumo Electrónica", "Comercial Sintética SRL", "RNC 1-31-00000-1", "Calle Uno 1", "1 × 1,500.00", "270.00", "RD$ 1,770.00"]) assert.ok(page.documentText().includes(text), `the document shows the server's «${text}»`);
  assert.deepEqual(page.green(), ["Emitir factura"], "one green button");
  await page.pass(0.6);
  assert.deepEqual(["Emitir factura", "Volver", "Guardar borrador"].map(page.off), [[false], [false], []], "Revisar reviews a draft that is saved");
  assert.ok(document.querySelector("#invoice-email-to, #invoice-email-cc, #invoice-email-message") === null, "Para, Cc and Mensaje are hidden");
  await page.click("Emitir factura");
  assert.deepEqual(page.calls.find(call => call.route === "issue")?.body, { expected_version: 1, digest: reviewDigest });
  assert.deepEqual(page.routes(start).toSorted(), ["issue", "list", "read", "review"]);
  assert.equal(page.editorOpen(), false);
  assert.equal(page.title(), "E320000000001"); assert.deepEqual(page.badge(), ["Emitida", "approved"]);
  assert.deepEqual([page.focused(), document.activeElement?.getAttribute("role")], ["Emitida", "status"], "the result has the focus, and a screen reader says it");
  assert.deepEqual(page.foot(), ["Más", "Descargar factura"]);
});

test("the copy has the name of the Business that the server printed, on Revisar and in the open invoice, and no sheet has the name that the app has", async () => {
  const page = await mount(), review = held();
  page.on("review", () => review.answer);
  const names = () => ["Negocio sintético", "Colmado Sintético"].map(name => page.documentText().includes(name));
  await page.openRow();
  assert.deepEqual(names(), [false, false], "nobody knows the Business while the server checks");
  review.release(undefined); await page.settle();
  assert.deepEqual(names(), [false, true], "Revisar shows the name that goes out");
  await page.emitir();
  assert.deepEqual([page.badge()?.[0], names()], ["Emitida", [false, true]], "an invoice keeps its name after the Business changes its own");
});

test("while the server checks, Emitir is off and the screen says so, and Volver still works", async () => {
  const review = held();
  const page = await onRevisar({}, page => page.on("review", () => review.answer));
  assert.deepEqual([page.says(), page.off("Emitir factura")], [SAYS.checking, [true]]);
  await page.click("Emitir factura");
  assert.equal(page.routes().includes("issue"), false, "a tap while the server checks sends nothing");
  await page.click("Volver");
  assert.equal(page.heading(), "Condiciones");
  review.release({ digest: reviewDigest, representation: serverCopy() }); await page.settle();
  assert.equal(page.buttons("Emitir factura").length, 0, "an answer that comes after the person left does not bring Emitir back");
});

const MISSING = { "customer_input.tax_id": "required", "items.line-1.tax_treatment": "required" };
test.each([
  ["Completar", "Detalles", "invoice-line-1-taxTreatment"],
  ["Producto 1 · ITBISElige una opción.", "Detalles", "invoice-line-1-taxTreatment"],
  ["RNC o cédula del clienteCompleta este dato.", "Condiciones", "invoice-taxId"],
])("the missing details are rows in the order of the steps, and «%s» opens %s on its field", async (button, step, field) => {
  const page = await onRevisar({}, page => page.on("review", () => refusal(422, "invoice_not_ready", { field_errors: MISSING })));
  assert.deepEqual([...document.querySelectorAll('[data-testid="invoice-editor"] li')].map(row => row.textContent), ["Producto 1 · ITBISElige una opción.", "RNC o cédula del clienteCompleta este dato."]);
  assert.ok(page.focused().includes("Revisa estos datos"), "what is wrong has the focus");
  await page.click(button);
  const answer = document.getElementById(field);
  assert.deepEqual([page.heading(), answer !== null && answer.contains(document.activeElement)], [step, true]);
});

test.each([
  ["customer_input.tax_id", "required_from_250000", "Las facturas de consumo de RD$ 250,000.00 o más llevan el RNC o la cédula del cliente."],
  ["items.line-1.tax_treatment", "exempt_requires_zero", "Un concepto exento lleva 0% de impuesto."],
  ["notes", "provider_combined_max_250", "La nota, las condiciones y las instrucciones de pago suman más de 250 caracteres. Acórtalas."],
])("Revisar gives the reason that the server gave for %s (%s)", async (field, reason, line) => {
  const page = await onRevisar({}, page => page.on("review", () => refusal(422, "invoice_not_ready", { field_errors: { [field]: reason } })));
  assert.equal(document.querySelector('[data-testid="invoice-editor"] li small')?.textContent, line);
  assert.equal(page.buttons("Emitir factura").length, 0);
});

test("missing Business data names what is missing, and only a person who may change it gets the green way out", async () => {
  const refuse = (page: Awaited<ReturnType<typeof mount>>) => page.on("review", () => refusal(422, "invoice_issuer_incomplete", { field_errors: { address: "required", email: "required" } }));
  const owner = await onRevisar({ permissions: OWNER }, refuse);
  assert.equal(owner.heading(), "Completa los datos del negocio");
  for (const text of ["Dirección del negocio", "Correo del negocio"]) assert.ok(owner.has(text));
  assert.deepEqual([owner.green(), owner.buttons("Emitir factura").length, owner.buttons("Volver").length], [["Revisar datos del negocio"], 0, 1]);
  await owner.click("Revisar datos del negocio");
  assert.deepEqual(owner.opened, [{ kind: "business", tab: "datos" }]);
  await unmount();
  const editor = await onRevisar({ permissions: EDITOR }, refuse);
  assert.deepEqual([editor.green(), editor.buttons("Revisar datos del negocio").length, editor.buttons("Emitir factura").length], [[], 0, 0]);
});

test("the button to write opens the mail app once, also with a double click", async () => {
  const page = await onRevisar({}, page => page.on("review", () => refusal(422, "invoice_certificate_required")));
  const [mail] = [...document.querySelectorAll<HTMLAnchorElement>('[data-testid="invoice-editor"] a')], opened: boolean[] = [];
  const watch = (event: Event) => { opened.push(!event.defaultPrevented); event.preventDefault(); };
  document.addEventListener("click", watch);
  await page.act(async () => { for (const detail of [1, 2]) mail.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, detail })); });
  document.removeEventListener("click", watch);
  assert.deepEqual([mail.getAttribute("href"), opened], ["mailto:hola@cuadrao.ai", [true, false]]);
});

test("the type of income has a line only when it is not the usual one", async () => {
  const said = async (type: 1 | 5, language: "es-419" | "en") => {
    const page = await onRevisar({ language }, page => page.on("review", () => ({ digest: reviewDigest, representation: { ...serverCopy(), income_type: type } }))), note = [...document.querySelectorAll('[data-testid="invoice-editor"] p')].map(line => line.textContent ?? "").filter(text => /^(Tipo de ingreso|Income type)/.test(text));
    assert.ok(page.editorOpen()); await unmount();
    return note;
  };
  assert.deepEqual([await said(1, "es-419"), await said(5, "es-419"), await said(5, "en")], [[], ["Tipo de ingreso: Venta de activo depreciable"], ["Income type: Sale of depreciable assets"]]);
});

test("what came of the tap is in view and has the focus, and what the person asked for keeps it on the button", async () => {
  const page = await onRevisar({ width: 390 }), scroller = document.querySelector<HTMLElement>('[role="dialog"] .overflow-y-auto')!;
  const at = () => [scroller.scrollTop, page.focused()];
  page.on("issue", lost); page.on("read", lost);
  await page.pass(0.6); scroller.scrollTop = 500;
  const [emitir] = page.buttons("Emitir factura"); emitir.focus();
  await page.click("Emitir factura");
  assert.deepEqual(at(), [500, "Emitiendo…"], "nothing moves while the send runs");
  await page.pass(3);
  assert.deepEqual(at(), [0, SAYS.unknown.join("")]);
  const [check] = page.buttons("Consultar estado"); check.focus(); scroller.scrollTop = 500;
  await page.click("Consultar estado");
  assert.deepEqual(at(), [500, "Consultar estado"], "a read that fails leaves the person where they are");
  page.on("read", () => undefined);
  await page.click("Consultar estado");
  assert.deepEqual(at(), [0, SAYS.notIssued(LINE.moment).join("")]);
});

test("a review that gets no answer says so with no Emitir, and Reintentar asks again", async () => {
  const page = await onRevisar({}, page => page.on("review", (_, count) => count === 0 ? lost() : undefined));
  assert.deepEqual([page.says(), page.green(), page.buttons("Volver").length], [SAYS.failed, ["Reintentar"], 1]);
  await page.click("Reintentar");
  assert.deepEqual(page.says(), SAYS.ready);
  assert.deepEqual([page.green(), page.routes().filter(route => route === "review").length], [["Emitir factura"], 2]);
});

test.each<[string, (page: Page) => Promise<void>]>([
  ["the review", async () => {}],
  ["a change after the review", async page => { page.on("issue", (_, count) => count === 0 ? refusal(409, "invoice_review_changed") : undefined); await page.emitir(); }],
  ["a send that did not go out", async page => { page.on("issue", (_, count) => count === 0 ? (page.server.record = sentInvoice("not_sent", { diagnostic: "service_unreachable" })) : undefined); await page.emitir(); }],
  ["a status read that found no send", async page => { page.on("issue", (_, count) => count === 0 ? lost() : undefined); page.on("read", (_, count) => count === 1 ? lost() : undefined); await page.emitir(); await page.pass(3); await page.click("Consultar estado"); }],
])("after %s the copy shows at once, and Emitir is off with nothing under it until it has shown for 600 ms", async (_, arrive) => {
  const page = await onRevisar(); await arrive(page);
  const sends = () => page.routes().filter(route => route === "issue").length, before = sends();
  const emitir = () => [page.off("Emitir factura"), page.has("Comprobando…")];
  assert.ok(page.documentText().includes("RD$ 1,770.00"), "the copy is here");
  assert.deepEqual(emitir(), [[true], false], "«Comprobando…» is said only while the server checks, so nothing moves when Emitir turns on");
  await page.pass(0.59);
  assert.deepEqual(emitir(), [[true], false]);
  await page.pass(0.01);
  assert.deepEqual(emitir(), [[false], false]);
  await page.click("Emitir factura");
  assert.equal(sends(), before + 1, "one tap after the wait sends once");
});

test.each<[string, (page: Page) => Promise<void>]>([
  ["the mouse or a finger", async page => { await page.press("Emitir factura"); await page.release("Emitir factura"); }],
  ["a click with no press before it, as from the keyboard", async page => { await page.click("Emitir factura"); }],
])("someone who keeps clicking where Siguiente was sends nothing: a press on Emitir while it is off starts the 600 ms again, with %s", async (_, tap) => {
  const page = await onRevisar();
  const sends = () => page.routes().filter(route => route === "issue").length;
  for (const gap of [0.15, 0.45, 0.3, 0.45, 0.2, 0.45, 0.45, 0.15]) { await page.pass(gap); await tap(page); }
  assert.deepEqual([sends(), page.off("Emitir factura")], [0, [true]], "2.6 s of clicks, each less than 600 ms after the one before");
  await page.pass(0.59);
  assert.deepEqual(page.off("Emitir factura"), [true]);
  await page.pass(0.01);
  await tap(page);
  assert.equal(sends(), 1, "600 ms after the last press, one tap sends once");
});

test("a press that is still down when the 600 ms end is not a tap: the wait starts again at the press", async () => {
  const page = await onRevisar();
  await page.pass(0.59); await page.press("Emitir factura"); await page.pass(0.02);
  assert.deepEqual(page.off("Emitir factura"), [true]);
  await page.release("Emitir factura");
  assert.equal(page.routes().includes("issue"), false);
});

test("a press that began while Emitir was off never sends, however long the person holds it: the next tap sends once", async () => {
  const page = await onRevisar();
  const sends = () => page.routes().filter(route => route === "issue").length;
  await page.pass(0.1); await page.press("Emitir factura"); await page.pass(0.9);
  assert.deepEqual(page.off("Emitir factura"), [false], "600 ms after the press the button is on, and the finger is still down");
  await page.release("Emitir factura");
  assert.equal(sends(), 0);
  await page.press("Emitir factura"); await page.release("Emitir factura");
  assert.equal(sends(), 1);
});

test.each<[string, string, (page: Page) => Promise<() => void>]>([
  ["«Emitiendo…», and the send did not go out", "Emitiendo…", async page => { const send = held(); page.on("issue", (_, count) => count === 0 ? send.answer : undefined); await page.emitir(); return () => send.release(page.server.record = sentInvoice("not_sent", { diagnostic: "service_unreachable" })); }],
  ["«Consultar estado» while it asked, and the read found no send", "Consultar estado", async page => { const read = held(); page.on("issue", (_, count) => count === 0 ? lost() : undefined); page.on("read", (_, count) => count === 1 ? lost() : count === 2 ? read.answer : undefined); await page.emitir(); await page.pass(3); await page.click("Consultar estado"); return () => read.release(undefined); }],
])("a press that began on %s never sends when Emitir takes that place, however long the person holds it: the next tap sends once", async (_, shown, arrive) => {
  const page = await onRevisar(), answer = await arrive(page);
  const sends = () => page.routes().filter(route => route === "issue").length, before = sends();
  await page.press(shown); answer(); await page.settle();
  await page.pass(0.6);
  assert.deepEqual(page.off("Emitir factura"), [false], "Emitir is on, and the finger is still down");
  await page.release("Emitir factura");
  assert.equal(sends(), before);
  await page.press("Emitir factura"); await page.release("Emitir factura");
  assert.equal(sends(), before + 1);
});

test.each<[string, (page: Page) => Promise<void>]>([
  ["the keyboard", async page => { await page.click("Emitir factura"); }],
  ["more than the next click of a pointer", async page => { await page.release("Emitir factura"); await page.release("Emitir factura"); }],
])("a press that left Emitir with no click does not stop %s", async (_, later) => {
  const page = await onRevisar();
  await page.pass(0.1); await page.press("Emitir factura"); await page.pass(0.6);
  await later(page);
  assert.equal(page.routes().filter(route => route === "issue").length, 1);
});

test("the wait of a copy that the person left counts nothing for the next copy", async () => {
  const page = await onRevisar();
  await page.pass(0.3);
  await page.click("Volver"); await page.click("Siguiente");
  assert.equal(page.heading(), "Tu factura está lista");
  await page.pass(0.386);
  assert.deepEqual(page.off("Emitir factura"), [true], "686 ms after the first copy showed, and 386 ms after the second");
  await page.click("Emitir factura");
  assert.equal(page.routes().includes("issue"), false);
  await page.emitir();
  assert.equal(page.routes().filter(route => route === "issue").length, 1);
});

test.each([["a phone", 390, "Emitir factura"], ["a computer", 1440, "Volver"]] as const)("on %s a double tap on Siguiente opens Revisar, stays there and sends nothing", async (_, width, takesItsPlace) => {
  const page = await mount({ width });
  await page.editDraft(); await page.click("Siguiente"); await page.click("Siguiente");
  const lastOfFoot = () => [...document.querySelectorAll<HTMLButtonElement>("[data-footer-slot] button")].at(-1)!;
  assert.equal(lastOfFoot().textContent, "Siguiente");
  await page.act(async () => lastOfFoot().click()); await page.settle();
  await page.pass(0.15);
  assert.equal(lastOfFoot().textContent, takesItsPlace);
  await page.act(async () => { lastOfFoot().dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, detail: 2 })); }); await page.settle();
  assert.deepEqual([page.heading(), page.routes().includes("issue")], ["Tu factura está lista", false]);
});

test("the review itself counts no tap before 600 ms, and a tap that comes earlier starts them again, whatever the button does", async () => {
  const { act } = await import("react"), { createRoot } = await import("react-dom/client");
  const { useInvoiceReview } = await import("@/components/business-app/invoicing/use-invoice-review");
  const time = movedClock(), draft = sentInvoice(), sent: number[] = [];
  let review!: ReturnType<typeof useInvoiceReview>;
  function Probe() {
    review = useInvoiceReview({ review: async () => ({ digest: reviewDigest, representation: serverCopy() }), issue: async (_, version) => { sent.push(version); return { invoice: sentInvoice("accepted") }; }, read: async () => draft, onSent: () => {}, onKept: () => {}, onRead: () => {}, onSentElsewhere: () => {}, onRefused: () => {} }, time.clock);
    return null;
  }
  const host = document.createElement("div"); document.body.append(host); const root = createRoot(host);
  teardownWith(async () => { await act(async () => root.unmount()); host.remove(); });
  await act(async () => root.render(<Probe />));
  await act(async () => { await review.start(draft); });
  await act(async () => { time.pass(0.599); await review.issue(); });
  await act(async () => { time.pass(0.599); await review.issue(); });
  assert.deepEqual([review.view.kind, sent], ["ready", []]);
  await act(async () => time.pass(0.599));
  await act(async () => { review.press(); });
  await act(async () => { time.pass(0.599); await review.issue(); });
  assert.deepEqual(sent, [], "a press with no click starts the wait again too");
  await act(async () => time.pass(0.6));
  await act(async () => { await review.issue(); });
  assert.deepEqual(sent, [1]);
});

test("the review itself drops an answer that comes after it was cut: no Emitir for it, and no send with its digest", async () => {
  const { act } = await import("react"), { createRoot } = await import("react-dom/client");
  const { useInvoiceReview } = await import("@/components/business-app/invoicing/use-invoice-review");
  const time = movedClock(), draft = sentInvoice(), asked = [held(), held(), held()], sent: string[] = [], late = { digest: "0".repeat(64), representation: serverCopy() };
  let review!: ReturnType<typeof useInvoiceReview>, reviews = 0;
  function Probe() {
    review = useInvoiceReview({ review: () => asked[reviews++].answer as Promise<typeof late>, issue: async (_, __, digest) => { sent.push(digest); return { invoice: sentInvoice("accepted") }; }, read: async () => draft, onSent: () => {}, onKept: () => {}, onRead: () => {}, onSentElsewhere: () => {}, onRefused: () => {} }, time.clock);
    return null;
  }
  const host = document.createElement("div"); document.body.append(host); const root = createRoot(host);
  teardownWith(async () => { await act(async () => root.unmount()); host.remove(); });
  await act(async () => root.render(<Probe />));
  await act(async () => { void review.start(draft); });
  await act(async () => { review.leave(); asked[0].release(late); });
  assert.equal(review.view.kind, "idle", "the person left Revisar before the answer");
  await act(async () => { void review.start(draft); });
  await act(async () => { void review.start(draft); asked[1].release(late); });
  await act(async () => { time.pass(0.6); await review.issue(); });
  assert.deepEqual([review.view.kind, sent], ["checking", []], "the next review has no answer yet");
  await act(async () => { asked[2].release({ ...late, digest: reviewDigest }); });
  await act(async () => time.pass(0.6));
  await act(async () => { await review.issue(); });
  assert.deepEqual(sent, [reviewDigest], "Emitir sends the review that counts");
});

test("on Revisar only a tap on Emitir sends: no form is there for Enter to submit", async () => {
  const page = await onRevisar(); await page.pass(0.6);
  assert.deepEqual([document.querySelectorAll('[data-testid="invoice-editor"] :is(form,input,textarea)').length, page.buttons("Emitir factura").map(button => button.type)], [0, ["button"]]);
  await page.click("Emitir factura");
  assert.equal(page.routes().filter(route => route === "issue").length, 1);
});

test("entering Revisar saves a changed draft first, keeps the editor open, and saves nothing more while nothing changes", async () => {
  const page = await mount();
  await page.editDraft();
  const start = page.calls.length;
  await page.click("Siguiente"); await page.fill("#invoice-line-1-description", "Servicio de diciembre");
  await page.click("Siguiente"); await page.click("Siguiente");
  assert.deepEqual(page.routes(start), ["save", "review"]);
  assert.equal(page.server.record?.data.items[0].description, "Servicio de diciembre");
  assert.equal(page.heading(), "Tu factura está lista"); assert.equal(page.has("Guardado en este negocio."), false);
  await page.click("Volver"); await page.click("Siguiente");
  assert.deepEqual(page.routes(start), ["save", "review", "review"], "an unchanged draft is reviewed as it is saved");
  assert.equal(page.calls.findLast(call => call.route === "review")?.body.expected_version, 2);
  const [x] = [...document.querySelectorAll<HTMLButtonElement>('[data-testid="side-drawer"] button[aria-label="Cerrar"]')];
  await page.act(async () => x.click()); await page.settle();
  assert.equal(page.has("Descartar cambios"), false, "a saved draft closes without a question");
  assert.equal(page.rowBadge(), "Borrador");
});

test("a save that got no answer keeps its request on Condiciones, and the retry goes on to the review", async () => {
  const page = await mount();
  await page.editDraft();
  await page.click("Siguiente"); await page.fill("#invoice-line-1-description", "Servicio de diciembre"); await page.click("Siguiente");
  page.on("save", (_, count) => count === 0 ? lost() : undefined);
  await page.click("Siguiente");
  assert.equal(page.heading(), "Condiciones");
  assert.ok(page.has("No pudimos confirmar si se guardó. Reintenta la misma solicitud."));
  await page.click("Reintentar la misma solicitud");
  assert.equal(page.heading(), "Tu factura está lista");
});

test("the words are in English too", async () => {
  const page = await onRevisar({ language: "en" });
  await page.emitir("Issue invoice");
  assert.deepEqual(page.badge(), ["Issued", "approved"]);
});
