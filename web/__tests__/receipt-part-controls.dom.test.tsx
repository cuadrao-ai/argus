import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { type ReactNode, act } from "react";
import { createRoot } from "react-dom/client";
import { I18nextProvider } from "react-i18next";
import { BusinessContext, type BusinessContextValue } from "@/components/business-app/BusinessWorkspace";
import { createDossierFixtures, dossierFixtureIds } from "@/components/business-app/dossier-fixtures";
import DossierDetails from "@/components/business-app/dossier/DossierDetails";
import DossierDocument from "@/components/business-app/dossier/DossierDocument";
import { ReceiptPartActions, ReceiptPartConfirmation, useReceiptPartActions } from "@/components/business-app/dossier/ReceiptPartActions";
import { ReceiptMoreMenu } from "@/components/business-app/ReceiptReviewFooter";
import { receiptPartFailure } from "@/lib/receipt-part-errors";
import type { BusinessDossier, ReceiptPart } from "@/lib/business-dossier";
import { translate } from "./support/i18n-instance";

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
});
let close = async () => {};
afterEach(async () => { await close(); });
afterAll(async () => { await GlobalRegistrator.unregister(); });

const parts: ReceiptPart[] = (["web", "whatsapp"] as const).map((channel, i) => ({
  receipt_id: `file-${i}`, filename: `parte-${i}.pdf`, size_bytes: 1024,
  display_fields: i ? ["channel", "filename"] : ["channel", "sent_by", "filename", "size_bytes"],
  channel, sent_by: null, read_state: "read", media_type: "application/pdf", received_at: "2026-12-09T10:00:00Z",
}));

async function mount(overrides: Partial<BusinessDossier>, render: (dossier: BusinessDossier) => ReactNode) {
  const calls: string[] = [];
  const dossier = { ...await createDossierFixtures([{ id: "caja", nickname: "Caja", type: "cash", currency: "DOP" }]).dossier(dossierFixtureIds.ready), parts, ...overrides };
  const context = {
    chosen: { permissions: ["read"] }, records: {}, source: { separateParts: async (id: string) => { calls.push(id); } },
    openPanel: () => {}, openReceiptPart: (id: string) => calls.push(id),
  } as unknown as BusinessContextValue;
  const i18n = await translate("es-419");
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  close = async () => { await act(async () => root.unmount()); host.remove(); };
  await act(async () => root.render(<I18nextProvider i18n={i18n}><BusinessContext.Provider value={context}>{render(dossier)}</BusinessContext.Provider></I18nextProvider>));
  return { calls, id: dossier.draft_id, host };
}

function PartActionsHarness({ dossier, menu = false }: { dossier: BusinessDossier; menu?: boolean }) {
  const actions = useReceiptPartActions({ dossier, onProblem: problem => { if (problem) assert.fail(problem.text); } });
  const rows = <ReceiptPartActions dossier={dossier} disabled={false} actions={actions} />;
  return <>{menu ? <ReceiptMoreMenu groups={[rows]} /> : rows}<ReceiptPartConfirmation dossier={dossier} actions={actions} /></>;
}

for (const [state, add, separate, edits] of [
  ["Lector", false, false, false], ["single file", true, false, false],
  ["joined unchanged", false, true, false], ["joined with manual edits", false, true, true],
] as const) test(`Más follows the server's actions and hand-edits flag: ${state}`, async () => {
  const { calls, id, host } = await mount({ add_part_available: add, separate_available: separate, hand_edits: edits },
    dossier => <PartActionsHarness dossier={dossier} />);
  const addRow = host.querySelector<HTMLButtonElement>('[data-testid="receipt-add-part"]');
  const separateRow = host.querySelector<HTMLButtonElement>('[data-testid="receipt-separate"]');
  assert.ok((addRow !== null) === add);
  assert.ok((separateRow !== null) === separate);
  if (addRow) await act(async () => addRow.click());
  if (separateRow) await act(async () => separateRow.click());
  const dialog = document.querySelector('[role="alertdialog"]');
  assert.ok((dialog !== null) === edits);
  if (edits) {
    assert.equal(calls.length, 0);
    assert.ok(dialog?.textContent?.includes("Se perderán los cambios hechos a mano.") === true);
    const confirm = [...dialog!.querySelectorAll("button")].find(button => button.textContent === "Separar");
    assert.ok(confirm !== undefined);
    await act(async () => confirm!.click());
  }
  assert.deepEqual(calls, add || separate ? [id] : []);
});

test("opening the edited record's Separar confirmation closes Más", async () => {
  const { host } = await mount({ separate_available: true, hand_edits: true }, dossier =>
    <PartActionsHarness dossier={dossier} menu />);
  const more = host.querySelector<HTMLButtonElement>('button[aria-haspopup="menu"]');
  await act(async () => more?.click());
  assert.equal(more?.getAttribute("aria-expanded"), "true");
  await act(async () => host.querySelector<HTMLButtonElement>('[data-testid="receipt-separate"]')?.click());
  assert.equal(more?.getAttribute("aria-expanded"), "false");
  assert.equal(document.querySelector('[role="alertdialog"] h2')?.textContent, "¿Separar las partes?");
});

for (const count of [1, 2]) test(`the document viewer uses the original well for one file and an ordered stack for two: ${count}`, async () => {
  const files = parts.slice(0, count).map(part => ({
    file: { id: part.receipt_id, filename: part.filename, channel: part.channel, preview_media_type: null },
    reading: false,
  }));
  const { host } = await mount({}, () => <DossierDocument file={files[0].file} parts={files} />);
  const stack = host.querySelector('[data-testid="dossier-document-parts"]');
  assert.ok((stack !== null) === (count === 2));
  assert.equal(host.querySelectorAll('[data-testid="receipt-original-source"]').length, count);
  // happy-dom does not lay out CSS modules. Pin the CSS of the stage alongside the rendered structure.
  const css = readFileSync(new URL("../components/business-app/dossier/dossier.module.css", import.meta.url), "utf8");
  const rule = css.match(count === 1 ? /^\.docFill \{([^}]+)\}/m : /^\.docParts \{([^}]+)\}/m)?.[1] ?? "";
  if (count === 1) {
    assert.equal(host.querySelector("section")?.firstElementChild?.getAttribute("data-testid"), "receipt-original-source");
    assert.ok(rule.includes("align-items:center") && rule.includes("justify-content:center"));
  } else {
    assert.ok(rule.includes("flex-direction:column") && !rule.includes("justify-content:center"));
  }
  assert.deepEqual([...host.querySelectorAll('[data-testid="dossier-document-parts"] > div > p')].map(node => node.textContent),
    count === 1 ? [] : ["Parte 1 · Carga web", "Parte 2 · WhatsApp"]);
});

test("a refused part command asks for the current record, and a file the Business already holds says so", async () => {
  const i18n = await translate("es-419");
  const words = (code: string) => i18n.t(receiptPartFailure({ code }) ?? "");
  for (const code of ["parts_record_not_open", "parts_two_distinct_required", "parts_two_files_required", "parts_unavailable", "receipt_parts_unavailable"]) {
    assert.equal(words(`business_${code}`), "Este registro cambió. Abre la revisión actual y revísala antes de realizar otra acción.");
  }
  assert.equal(words("business_parts_file_already_linked"), "Ya estaba guardado.");
  assert.equal(words("document_page_limit"), "El documento tiene demasiadas páginas");
});

test("Detalles keeps both channel icons, with each value the server marks shown only once", async () => {
  const sender = { id: "rafael", kind: "member", person: { shown_as: "name", display_name: "Rafael de Prueba" } } as const;
  const first = { ...parts[0], sent_by: sender, filename: "comprobante.png" };
  const next = { ...parts[1], sent_by: sender, filename: first.filename, display_fields: ["channel"] as const };
  const { host } = await mount({ parts: [first, next] }, dossier => <DossierDetails dossier={dossier} busy={false} viewableFiles={[]} />);
  const row = (field: string) => host.querySelector(`[data-fact="${field}"]`);
  assert.equal(row("sent_by")?.textContent, "Enviado porRafael de Prueba");
  assert.equal(row("filename")?.textContent, "Nombrecomprobante.png");
  assert.match(row("size_bytes")?.textContent ?? row("size")?.textContent ?? "", /^Tamaño1\s*kB$/i);
  const group = row("channel")?.querySelector('[role="group"]');
  assert.equal(group?.querySelectorAll("svg").length, 2);
  assert.equal(group?.getAttribute("aria-label"), "Parte 1 · Carga web, Parte 2 · WhatsApp");
});
