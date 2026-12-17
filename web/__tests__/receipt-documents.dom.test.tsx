import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessDossier } from "@/lib/business-dossier";
import type { BusinessContextValue, BusinessPanelState } from "@/components/business-app/BusinessWorkspace";
import { createDossierFixtures, dossierFixtureIds } from "@/components/business-app/dossier-fixtures";
import { translate } from "./support/i18n-instance";

const pages: number[] = [];
mock.module("@/components/business-app/receipt-pdf-renderer", () => ({
  loadReceiptPdf: async () => ({
    pageCount: 2,
    drawPage: async (page: number, canvas: HTMLCanvasElement) => {
      pages.push(page);
      canvas.width = 600;
      canvas.height = 800;
      return { width: canvas.width, height: canvas.height };
    },
    destroy: async () => {},
  }),
}));

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost" });
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  Object.defineProperty(HTMLElement.prototype, "clientWidth", { configurable: true, get: () => 600 });
  Object.defineProperty(HTMLElement.prototype, "clientHeight", { configurable: true, get: () => 500 });
  HTMLCanvasElement.prototype.getContext = (() => ({})) as unknown as typeof HTMLCanvasElement.prototype.getContext;
});
let cleanup = async () => {};
afterEach(async () => { await cleanup(); pages.length = 0; });
afterAll(async () => { await GlobalRegistrator.unregister(); });

const filename = "lote.pdf";
const ready = { group: "listo", reason: null, label: "ready" } as const;
const origin = {
  parent_draft_id: "scan", page: 2, index: 1, count: 3,
  area: { left: 0, top: 0, right: .4, bottom: .5 },
  siblings: [{ draft_id: "next", name: "Dos", page: 2, area: { left: .5, top: .1, right: 1, bottom: .6 } }],
};
const parent = {
  converted: false, create_available: true, documents: [
    { index: 1, merchant: "Uno", page: 1, amount: "250", occurred_on: "2026-12-14", currency: "DOP" },
    { index: 2, merchant: "Dos", page: 2, amount: "200", occurred_on: null, currency: "DOP" },
    { index: 3, merchant: "Tres", page: 2, amount: null, occurred_on: "2026-12-13", currency: "DOP" },
  ],
};

async function mount(over: Partial<BusinessDossier> = {}, draftIds?: string[]) {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const { default: Panel } = await import("@/components/business-app/ReceiptReviewPanel");
  const i18n = await translate("es-419");
  const documentData = await createDossierFixtures([{ id: "acct-ops", nickname: "Caja", type: "cash", currency: "DOP" }]).dossier(dossierFixtureIds.ready);
  const source = { id: "file", connection_id: "original", kind: "attachment", channel: "web", media_type: "application/pdf", preview_media_type: "application/pdf", received_at: "2026-12-14T18:00:00Z", filename } as const;
  const history = over.document_origin ? [{
    ...documentData.history[0], actor: { ...documentData.history[0].actor, actor_kind: "extractor" },
    part_change: { action: "document_created", other_receipt_id: source.connection_id, hand_edits_lost: false },
  }] : documentData.history;
  const dossier = { ...documentData, history, draft_id: "scan", title: filename, delete_available: true, version: 7,
    original_connection_id: source.connection_id, retained_source_ids: [source.id], sources: [source],
    origin: { ...source, size_bytes: 32, sent_by: null }, duplicate_candidates: [], review_flags: [], blockers: [],
    bandeja_group: over.document_list ? { group: "attention", label: "needs_attention", reason: "several_purchases" } : ready, ...over };
  const opened: BusinessPanelState[] = [];
  const sent: unknown[][] = [];
  const requested: string[] = [];
  const openedDossiers: string[] = [];
  const value = {
    source: {
      mode: "live", dossier: async (id: string) => { openedDossiers.push(id); return dossier; }, receipts: async () => [],
      receiptSource: async (id: string) => { requested.push(id); return new Blob(["pdf"], { type: "application/pdf" }); },
      dgiiFields: async () => ({ "606": [], "607": [] }), deleteDocument: async () => {}, addReceiptPart: async () => {},
      createDocuments: async (...args: unknown[]) => { sent.push(args); return { draft_ids: ["first", "next"] }; },
    },
    records: { inbox: [], workspace: null }, guardPanel: () => () => undefined, reload: () => undefined,
    openPanel: (p: BusinessPanelState) => opened.push(p),
    panel: { kind: "draft", draftId: dossier.draft_id, list: "inbox", reviewList: draftIds ? { scope: "batch", receiptIds: draftIds } : undefined },
    userId: "member", revision: 0,
    chosen: { grant_id: "owner", role: "owner", space_id: dossier.space_id, permissions: ["read", "download"], capabilities: ["read", "prepare", "approve"] },
    actions: { create: [] },
  } as unknown as BusinessContextValue;
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  cleanup = async () => { await act(async () => root.unmount()); host.remove(); };
  const settle = async () => { await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)); }); };
  await act(async () => root.render(<I18nextProvider i18n={i18n}><BusinessContext.Provider value={value}><Panel target={{ kind: "draft", id: dossier.draft_id }} /></BusinessContext.Provider></I18nextProvider>));
  await settle();
  const all = (selector: string) => [...host.querySelectorAll<HTMLElement>(selector)];
  const buttons = () => all("button");
  const button = (label: string) => buttons().find(b => b.textContent?.trim() === label || b.getAttribute("aria-label") === label);
  const checkboxes = () => [...host.querySelectorAll<HTMLInputElement>("input[type=checkbox]")];
  const click = async (el?: HTMLElement) => { if (!el) throw new Error("control not on screen: " + host.textContent?.slice(0, 240)); await act(async () => el.click()); await settle(); };
  return { sent, requested, openedDossiers, opened, all, buttons, button, click, checkboxes, text: () => host.textContent ?? "" };
}

test("a scan before creation uses the frame, selects all, leaves missing date and total blank and moves to the row's page", async () => {
  const ui = await mount({ document_list: parent }, ["scan", "other"]);
  assert.match(ui.text(), /Compras leídas en este documento/);
  assert.match(ui.text(), /Necesita atención/);
  assert.match(ui.text(), /Varias compras en un documento/);
  assert.match(ui.text(), /1 de 2/);
  assert.equal(ui.all('[role="tab"]').length, 0);
  assert.equal(Boolean(ui.button("Eliminar documento")), true);
  assert.equal(Boolean(ui.button("Más") || ui.button("Aceptar")), false);
  assert.equal(ui.text().match(/Sin dato/g)?.length, 2);
  assert.deepEqual(ui.checkboxes().map(b => b.checked), [true, true, true, true]);
  assert.match(ui.text(), /3 seleccionados/);
  assert.match(ui.text(), /Crear 3 documentos/);
  await ui.click(ui.buttons().find(b => b.textContent?.includes("Dos")));
  assert.equal(pages.at(-1), 2);
  assert.deepEqual(ui.requested, ["original"]);
});

test("none, one and several selected; only intended row indexes are sent and returned drafts own the run", async () => {
  const ui = await mount({ document_list: parent });
  await ui.click(ui.checkboxes()[0]);
  assert.equal(ui.button("Crear documentos")?.hasAttribute("disabled"), true);
  await ui.click(ui.checkboxes()[1]);
  assert.match(ui.text(), /Crear 1 documento/);
  await ui.click(ui.checkboxes()[3]);
  await ui.click(ui.button("Crear 2 documentos"));
  assert.equal(ui.sent.length, 1);
  assert.deepEqual(ui.sent[0].slice(0, 3), ["scan", 7, [1, 3]]);
  assert.equal(typeof ui.sent[0][3], "string");
  assert.deepEqual(ui.opened, [{ kind: "draft", draftId: "first", list: "inbox", reviewList: { scope: "batch", receiptIds: ["first", "next"] } }]);
});

test("read-only answers still show all purchases and allow moving between pages without selection or actions", async () => {
  const ui = await mount({ document_list: { ...parent, create_available: false }, delete_available: false });
  assert.match(ui.text(), /Dos/);
  assert.doesNotMatch(ui.text(), /Crear|[Ss]eleccion|Eliminar documento/);
  assert.equal(ui.checkboxes().length, 0);
  await ui.click(ui.buttons().find(b => b.textContent?.includes("Dos")));
  assert.equal(pages.at(-1), 2);
});

test("the converted parent links created documents and only still-available rows can be created", async () => {
  const ui = await mount({ document_list: { ...parent, converted: true, documents: [
    { ...parent.documents[0], draft_id: "first", bandeja_group: { group: null, label: "accepted", reason: null } },
    { ...parent.documents[1], draft_id: "next", bandeja_group: ready },
    parent.documents[2],
  ] }, bandeja_group: null, delete_available: false }, ["scan", "other"]);
  assert.doesNotMatch(ui.text(), /Necesita atención|Eliminar documento|1 de 2/);
  assert.match(ui.text(), /Aceptado/);
  assert.match(ui.text(), /Listo para aceptar/);
  assert.match(ui.text(), /Crear 1 documento/);
  assert.equal(ui.checkboxes().length, 2);
  await ui.click(ui.buttons().find(b => b.textContent?.includes("Uno")));
  assert.equal(ui.opened.at(-1)?.kind, "draft");
  assert.equal((ui.opened.at(-1) as { draftId: string }).draftId, "first");
});

test("the first created document remains an ordinary dossier with a single file, crop, sibling links and history back to the parent", async () => {
  const ui = await mount({ document_origin: origin, draft_id: "first", document_type: "venta" }, ["first", "next"]);
  assert.match(ui.text(), /1 de 2/);
  assert.match(ui.text(), /Listo para aceptar/);
  assert.match(ui.text(), /Venta/);
  assert.equal(pages.at(-1), 2);
  assert.equal(Boolean(ui.button("Esta compra")), true);
  await ui.click(ui.button("Original"));
  assert.deepEqual(ui.requested, ["original"]);
  assert.equal(ui.all("[data-receipt-spotlight]").length, 1);
  await ui.click(ui.button("Página anterior"));
  assert.equal(ui.all("[data-receipt-spotlight]").length, 0);
  await ui.click(ui.button("Página siguiente"));
  await ui.click(ui.button("Dos"));
  assert.equal((ui.opened.at(-1) as { draftId: string }).draftId, "next");
  await ui.click(ui.button("Historial"));
  assert.match(ui.text(), /Viene de lote\.pdf \(1 de 3\).*Leído.*Llegó por/);
  await ui.click(ui.button(filename));
  assert.equal((ui.opened.at(-1) as { draftId: string }).draftId, "scan");
});

test("twenty created documents use one open dossier and one file, including the other outlines", async () => {
  const siblings = Array.from({ length: 19 }, (_, i) => ({
    ...origin.siblings[0], name: String(i + 2), draft_id: "doc-" + (i + 2),
  }));
  const ui = await mount({ document_origin: { ...origin, count: 20, siblings }, draft_id: "first" });
  await ui.click(ui.button("Original"));
  assert.equal(Boolean(ui.button("20")), true);
  await ui.click(ui.button("Esta compra"));
  await ui.click(ui.button("Original"));
  assert.deepEqual(ui.openedDossiers, ["first"]);
  assert.deepEqual(ui.requested, ["original"]);
});

test("a child with gaps offers exactly the server's add-part action", async () => {
  const ui = await mount({ document_origin: origin, add_part_available: true,
    bandeja_group: { group: "attention", reason: "check_details", label: "needs_attention" } });
  await ui.click(ui.button("Más"));
  assert.equal(document.querySelector('[data-testid="receipt-add-part"]')?.textContent?.trim(), "Agregar otra parte");
});

test("a child without an area starts on its page, with no invented crop or add-part action", async () => {
  const ui = await mount({ document_origin: { ...origin, area: null }, add_part_available: false });
  assert.equal(pages.at(-1), 2);
  assert.equal(Boolean(ui.button("Esta compra")), true);
  await ui.click(ui.button("Original"));
  assert.equal(ui.all("[data-receipt-spotlight]").length, 0);
  await ui.click(ui.button("Más"));
  assert.equal(document.querySelectorAll('[data-testid="receipt-add-part"]').length, 0);
});

test("the ordinary list still renders with no create action when the dossier carries no document list", async () => {
  const ui = await mount({ read_purchases: [{ ...parent.documents[0], kind_hint: "expense" }] });
  assert.match(ui.text(), /Compras leídas en este documento/);
  assert.match(ui.text(), /Uno/);
  assert.doesNotMatch(ui.text(), /Crear|Esta compra/);
});
