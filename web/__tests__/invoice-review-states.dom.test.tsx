import assert from "node:assert/strict";
import { test } from "bun:test";
import { supportEmail } from "@/lib/support-email";
import type { SavedInvoice } from "@/lib/business-invoices-api";
import { readyInvoice, sentInvoice } from "./fixtures/business-invoice-fixture";
import { EDITOR, OWNER, held, lost, onRevisar, refusal, registerEmitirPage, type Page } from "./fixtures/invoice-emitir-page";

await registerEmitirPage();

type Words = readonly [spanish: string, english: string];
const REJECTED = sentInvoice("rejected", { authority_reason: { code: "1385", message: "El RNC del comprador no es válido." } });
const NUMBER_USED = sentInvoice("not_sent", { diagnostic: "number_already_used" });
/** The same draft after another person saved it. */
const NEWER: SavedInvoice = { ...sentInvoice(), version: 2, data: { ...readyInvoice(), notes: "Nota de otra persona" } };
const LANGUAGES = ["es-419", "en"] as const, WIDTHS = [["a phone", 390], ["a computer", 1440]] as const;
const EMITIR: Words = ["Emitir factura", "Issue invoice"], BACK: Words = ["Volver", "Back"];
const HELP: Words = ["Dale una última mirada. Al emitirla, la enviamos a la DGII y ya no podrás cambiarla.", "Take one last look. When you issue it, we send it to the DGII and you can no longer change it."];
const READY: Words = ["Tu factura está lista", "Your invoice is ready"], BUSINESS: Words = ["Completa los datos del negocio", "Complete your business details"];
const WRITE: Words = ["Tu borrador se conserva. Escríbenos y te ayudamos.", "Your draft is saved. Email us and we will help."], MAIL: Words = [`Escribir a ${supportEmail}`, `Email ${supportEmail}`];
const CHANGED: [heading: Words, lines: Words[]] = [["Los datos cambiaron", "The details changed"], [["Revisa la factura otra vez antes de emitirla.", "Check the invoice again before issuing it."]]];
const issuer = (page: Page) => page.on("review", () => refusal(422, "invoice_issuer_incomplete", { field_errors: { address: "required", email: "required" } }));

/** `send`: Emitir is there, with the total beside it on a phone and green corners on a computer. `fix`: something is missing. `lost`: nobody knows whether it went out. `news`: a screen reader stops for it. */
type State = { says: [heading: Words, lines: Words[]]; button: Words | null; off?: true; news?: false; kind: "send" | "fix" | "lost"; record?: SavedInvoice; permissions?: typeof OWNER; before?: (page: Page) => void; then?: (page: Page, at: 0 | 1) => Promise<void> };
/** The table of Revisar of #3080, and the review that gets no answer. */
const STATES: Record<string, State> = {
  "the check runs": { says: [["Comprobando…", "Checking…"], [HELP]], button: EMITIR, off: true, news: false, kind: "send", before: page => page.on("review", () => held().answer) },
  "nothing is missing": { says: [READY, [HELP]], button: EMITIR, news: false, kind: "send" },
  "the send runs": { says: [READY, [HELP]], button: ["Emitiendo…", "Issuing…"], off: true, news: false, kind: "send", before: page => page.on("issue", () => held().answer), then: (page, at) => page.emitir(EMITIR[at]) },
  "a detail is missing": { says: [["Revisa estos datos", "Check these details"], [["Tu borrador se conserva.", "Your draft is saved."]]], button: ["Completar", "Complete"], kind: "fix", before: page => page.on("review", () => refusal(422, "invoice_not_ready", { field_errors: { "customer_input.tax_id": "required" } })) },
  "business details are missing": { says: [BUSINESS, []], button: ["Revisar datos del negocio", "Review business details"], kind: "fix", before: issuer },
  "business details are missing, and an Editor sees it": { says: [BUSINESS, [["Solo el dueño o un administrador puede cambiar estos datos.", "Only the owner or an administrator can change these details."]]], button: null, kind: "fix", permissions: EDITOR, before: issuer },
  "there is no valid certificate": { says: [["Falta un certificado digital vigente para emitir", "You need a valid digital certificate to issue"], [WRITE]], button: MAIL, kind: "fix", before: page => page.on("review", () => refusal(422, "invoice_certificate_required")) },
  "there are no fiscal numbers": { says: [["No hay comprobantes disponibles para consumo", "There are no fiscal numbers available for consumer"], [WRITE]], button: MAIL, kind: "fix", before: page => page.on("review", () => refusal(422, "invoice_range_unavailable")) },
  "the details changed after the review": { says: CHANGED, button: EMITIR, kind: "send", before: page => page.on("issue", () => refusal(409, "invoice_review_changed")), then: (page, at) => page.emitir(EMITIR[at]) },
  "another person edited the draft": { says: CHANGED, button: EMITIR, kind: "send", before: page => page.on("issue", () => { page.server.record = NEWER; return refusal(409, "invoice_version_conflict"); }), then: (page, at) => page.emitir(EMITIR[at]) },
  "it could not be issued": { says: [["No pudimos emitir esta factura", "We couldn't issue this invoice"], [["Sigue como borrador. Otro sistema ya usó ese número. Emítela de nuevo y usaremos el siguiente.", "It is still a draft. Another system already used that number. Issue it again and we will use the next one."]]], button: EMITIR, kind: "send", before: page => page.on("issue", () => (page.server.record = NUMBER_USED)), then: (page, at) => page.emitir(EMITIR[at]) },
  "nobody answers": { says: [["Todavía no sabemos si la DGII recibió esta factura", "We don't know yet whether the DGII received this invoice"], [["No hagas otra por la misma venta.", "Don't make another one for the same sale."]]], button: ["Consultar estado", "Check status"], kind: "lost", before: page => page.on("issue", lost), then: async (page, at) => { page.on("read", lost); await page.emitir(EMITIR[at]); await page.pass(3); } },
  "a rejected invoice is corrected": { says: [["La DGII rechazó esta factura", "The DGII rejected this invoice"], [["Edítala y emítela de nuevo. Llevará otro número.", "Edit it and issue it again. It will get a new number."], ["La DGII dice: “El RNC del comprador no es válido.” (código 1385)", "The DGII says: “El RNC del comprador no es válido.” (code 1385)"]]], button: EMITIR, kind: "send", record: REJECTED, then: (page, at) => page.click(["Editar", "Edit"][at]) },
  "the review gets no answer": { says: [["No pudimos cargar estos datos", "We could not load these records"], [["Tu borrador se conserva.", "Your draft is saved."]]], button: ["Reintentar", "Retry"], kind: "fix", before: page => page.on("review", lost) },
};
const PENCILS: Words[] = [["Editar cliente", "Edit customer"], ["Editar detalles", "Edit details"], ["Editar condiciones", "Edit terms"]];
const follows = (first: Element | null, second: Element | null) => first !== null && second !== null && (first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0;

for (const [name, state] of Object.entries(STATES)) for (const [at, language] of LANGUAGES.entries()) for (const [device, width] of WIDTHS) test(`step 4 on ${device}, ${language}, when ${name}`, async () => {
  const its = at as 0 | 1, page = await onRevisar({ language, width, record: state.record, permissions: state.permissions }, state.before);
  await state.then?.(page, its); await page.pass(0.6);
  const [heading, lines] = state.says, button = state.button?.[its] ?? null, phone = width === 390;
  assert.deepEqual(page.says(), [heading[its], ...lines.map(line => line[its])]);
  assert.deepEqual(page.green(), button === null ? [] : [button], "one green button");
  if (button !== null && !button.includes("@")) assert.deepEqual(page.off(button), [state.off === true]);
  const slot = document.querySelector("[data-footer-slot]"), paper = document.querySelector('[data-testid="invoice-paper"]'), words = document.querySelector('[data-testid="invoice-editor"] h3');
  const total = ["Total con ITBIS", "Total with ITBIS"][its];
  if (phone) assert.equal(slot?.textContent ?? null, button === null ? null : `${state.kind === "send" ? `${total}RD$ 1,770.00` : ""}${button}`, "the foot of a phone has the button, and the total only beside Emitir");
  else assert.equal(slot?.textContent ?? null, state.kind === "lost" ? null : BACK[its], "a computer has only the way back in its foot");
  assert.equal(page.buttons(BACK[its]).length, state.kind === "lost" ? 0 : 1);
  assert.deepEqual(PENCILS.map(pencil => page.buttons(pencil[its]).length), Array(3).fill(state.kind === "lost" ? 0 : 1), "the invoice has its pencils, but never after a lost answer");
  assert.deepEqual([paper !== null, paper?.hasAttribute("data-active")], [true, state.kind === "send"], "the green corners are for an invoice that can go out");
  assert.ok(follows(words, paper), "the words come before the invoice");
  assert.equal(words?.closest("[role]")?.getAttribute("role"), state.news === false ? "status" : "alert");
  assert.equal(document.querySelectorAll('[data-testid="invoice-editor"] dl dt').length, document.querySelectorAll('[data-testid="invoice-paper"] dl dt').length, "no list of facts repeats what the invoice shows");
});
