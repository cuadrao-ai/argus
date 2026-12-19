import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessCapture, ReceiptDetail, ReceiptActivityCounts } from "@/lib/business-api";
import type { BusinessDataSource } from "@/components/business-app/business-data";

mock.module("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(""), usePathname: () => "/biz", useRouter: () => ({ push() {}, replace() {} }) }));
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 1280, height: 900 });
  Object.defineProperty(globalThis, "IS_REACT_ACT_ENVIRONMENT", { configurable: true, writable: true, value: true });
});
afterAll(async () => { await GlobalRegistrator.unregister(); });
const PREVIEW_PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aPlkAAAAASUVORK5CYII=";
const cleanups: (() => Promise<void>)[] = [];
let restorePurged = false;
// The Bandeja label the dossier serves; undefined leaves the sample's own.
let dossierLabel: "needs_attention" | null | undefined;
afterEach(async () => { while (cleanups.length) await cleanups.pop()!();
  (await import("@/components/business-app/foundation/toasts")).clearToasts(); document.body.innerHTML = ""; restorePurged = false; dossierLabel = undefined; });

async function mount(role: "owner" | "admin" | "editor" | "viewer" = "owner", failFirst = false, noteCount = 0, deletedDossier = false, extra: (rows: { ready: ReceiptDetail; blurry: ReceiptDetail }) => ReceiptDetail[] = () => [], readingOff = false, typedNotes = false) {
  window.history.replaceState(null, "", "/biz");
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const spanish = (await import("@/public/locales/es-419/common.json")).default;
  const { BusinessWorkspaceProvider, useBusiness } = await import("@/components/business-app/BusinessWorkspace");
  const { ToastBoundary } = await import("@/components/business-app/foundation/ToastViewport");
  const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
  const BusinessPanel = (await import("@/components/business-app/BusinessPanel")).default;
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const { setChosenGrant } = await import("@/lib/business-grant");
  setChosenGrant(role === "owner" ? null : "synthetic-role");
  const fixture = createFixtureBusinessDataSource({ receiptReading: readingOff ? { disclosure_token: null } : undefined });
  const ready = await fixture.receipt("rcpt-ferreteria");
  const blurry = await fixture.receipt("rcpt-blurry");
  const deletion = { actor: { actor_id: "c93a5c81-2f69-4c0d-932e-1a7c5526c941", display_name: "María Pérez", shown_as: "name" }, at: "2026-11-12T10:00:00Z", purge_at: "2026-11-19T10:00:00Z", key: "earlier-delete", previous_state: { state: "open", group: "attention" as const } };
  let dossierDeleted = true;
  let items: ReceiptDetail[] = [
    { ...blurry, id: "attention", title: "Documento equivocado", merchant: "Documento equivocado", filename: "Documento equivocado", delete_available: true, bandeja_group: { group: "attention", reason: "unreadable", label: "cant_read", draft_id: null, version: null } },
    { ...ready, id: "ready", title: "Documento listo", merchant: "Documento listo", delete_available: true, bandeja_group: { group: "listo", reason: null, draft_id: ready.draft_id, version: 1 } },
    { ...ready, id: "reading", title: "Documento leyendo", merchant: "Documento leyendo", delete_available: false, bandeja_group: { group: "reading", reason: null, draft_id: null, version: null }, bandeja: { por_revisar: false, con_problema: false, leyendo: true } },
    { ...ready, id: "approved", title: "Documento aceptado", merchant: "Documento aceptado", status: "confirmed", delete_available: false, bandeja_group: { group: null, reason: null, draft_id: null, version: null } },
    { ...(deletedDossier ? ready : blurry), id: "deleted", title: "Documento eliminado", merchant: "Documento eliminado", filename: "Documento eliminado", status: "dismissed", delete_available: false, restore_available: true, deleted: deletion, bandeja_group: { group: "eliminados", reason: null, draft_id: null, version: null } },
    ...extra({ ready, blurry }),
  ];
  const listed = items.filter(item => !item.deleted).length;
  let notes: BusinessCapture[] = Array.from({ length: noteCount }, (_, index) => ({ draft_id: index ? `deleted-note-${index}` : "deleted-note", version: 2, revision: 1, source_id: `note-source-${index}`, text: index === 50 ? "Documento antiguo" : index ? `Documento anotado ${index}` : "Documento anotado", received_at: new Date(Date.UTC(2026, 10, 12, 9) - index * 60_000).toISOString(), review_state: "dismissed", deleted: deletion, delete_available: false, restore_available: true, bandeja_group: { group: "eliminados", reason: null, draft_id: index ? `deleted-note-${index}` : "deleted-note", version: 2 } }));
  const counts = (): ReceiptActivityCounts => ({ reading_count: 1, unread_count: 0, presentation: "none", pending_review_count: 3, ready_to_review_count: 1, bandeja_attention_count: 1, bandeja_listo_count: 1, bandeja_eliminados_count: 11 });
  const captureOffsets: number[] = [];
  const calls: { id: string; key: string }[] = [];
  const restores: string[] = [];
  const purges: { id: string; key: string }[] = [];
  const source: BusinessDataSource = {
    ...fixture,
    workspace: async () => ({ ...await fixture.workspace(), typed_notes_available: typedNotes }),
    spaces: async () => (await fixture.spaces()).map(space => ({ ...space, role: role === "owner" ? "owner" : "accountant", business_role: role, grant_id: role === "owner" ? space.grant_id : "synthetic-role", capabilities: role === "owner" ? space.capabilities : role === "viewer" ? ["read"] : ["read", "prepare"] })),
    receipts: async view => view === "all" ? items : items.filter(item => !item.deleted),
    receiptPage: async view => ({ items: view === "all" ? items : items.filter(item => !item.deleted), activity: counts() }),
    receiptActivity: async () => counts(),
    receipt: async id => items.find(item => item.id === id) ?? fixture.receipt(id),
    dossier: async id => {
      const current = await fixture.dossier(deletedDossier ? ready.draft_id! : id);
      return deletedDossier ? {
        ...current, draft_id: id, version: dossierDeleted ? 3 : 4,
        review_state: dossierDeleted ? "dismissed" : "open",
        deleted: dossierDeleted ? deletion : null,
        delete_available: !dossierDeleted, restore_available: dossierDeleted,
        approval_available: !dossierDeleted, approval_action: dossierDeleted ? null : current.approval_action,
        declaration_editable: !dossierDeleted, document_type_editable: !dossierDeleted,
      } : { ...current, delete_available: true, restore_available: false, ...(dossierLabel === undefined ? {} : { bandeja_group: { group: "attention" as const, reason: "missing_ncf" as const, label: dossierLabel, draft_id: id, version: current.version } }) };
    },
    captures: async (limit = 20, view, offset = 0) => {
      if (view === "eliminados") captureOffsets.push(offset);
      const matching = notes.filter(note => view === "eliminados" ? !!note.deleted : !note.deleted);
      return { items: matching.slice(offset, offset + limit), has_more: offset + limit < matching.length };
    },
    receiptSource: async () => new Blob([Buffer.from(PREVIEW_PNG, "base64")], { type: "image/png" }),
    uploadReceipt: async () => items.find(item => item.id === "deleted")!,
    emailDeliveries: async () => [],
    deleteDocument: async (id, key) => {
      calls.push({ id, key });
      if (failFirst && calls.length === 1) throw new Error("synthetic outage");
      items = items.map(item => item.id === id || item.draft_id === id ? { ...item, status: "dismissed", deleted: deletion, delete_available: false, restore_available: true, bandeja_group: { ...item.bandeja_group!, group: "eliminados" } } : item);
      return { document_id: id, deleted: true, inbox_counts: counts() };
    },
    purgeDocument: async (id, key) => {
      purges.push({ id, key });
      if (failFirst && purges.length === 1) throw new Error("synthetic outage");
      items = items.filter(item => item.id !== id);
      notes = notes.filter(note => note.draft_id !== id);
      return { document_id: id, deleted: true, inbox_counts: counts() };
    },
    restoreDocument: async id => {
      restores.push(id);
      if (restorePurged) {
        items = items.filter(item => item.id !== id);
        throw Object.assign(new Error("Purged"), { status: 404, code: "business_document_purged" });
      }
      dossierDeleted = false;
      notes = notes.map(note => note.draft_id === id ? { ...note, review_state: "open", deleted: null, delete_available: true, restore_available: false, bandeja_group: { ...note.bandeja_group!, group: "attention" } } : note);
      items = items.map(item => item.id === id || item.draft_id === id ? { ...item, status: "needs_attention", deleted: null, delete_available: true, restore_available: false, bandeja_group: { ...item.bandeja_group!, group: "attention" } } : item);
      return { document_id: id, deleted: false, inbox_counts: counts() };
    },
  };
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
  let api: ReturnType<typeof useBusiness>;
  function Probe() { api = useBusiness(); return <BusinessPanel />; }
  const host = document.createElement("div"); document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => { root.render(<I18nextProvider i18n={i18n}><BusinessConsentTestProvider accepted><ToastBoundary><BusinessWorkspaceProvider source={source}><Probe /></BusinessWorkspaceProvider></ToastBoundary></BusinessConsentTestProvider></I18nextProvider>); });
  cleanups.push(async () => { await act(async () => root.unmount()); host.remove(); setChosenGrant(null); });
  const wait = async (done: () => boolean) => {
    for (let i = 0; i < 80; i++) { await act(async () => { await new Promise(resolve => setTimeout(resolve, 25)); }); if (done()) return; }
    assert.fail(`did not settle: ${document.body.textContent?.slice(0, 600)}`);
  };
  await act(async () => api!.openPanel({ kind: "inbox" }));
  await wait(() => api!.chosen !== null && api!.records.receiptActivity?.bandeja_eliminados_count === 11);
  await wait(() => document.querySelectorAll('[data-testid="reception-row"]').length === listed);
  const click = async (element: HTMLElement | null) => { assert.ok(element); await act(async () => element!.click()); };
  const button = (label: string, within: ParentNode = document) => [...within.querySelectorAll<HTMLButtonElement>("button")].find(node => node.textContent?.trim() === label) ?? null;
  return { act, wait, click, button, calls, restores, purges, captureOffsets, source, items, api: () => api! };
}

test("trash belongs only to the server attention row and only the owner", async () => {
  for (const role of ["owner", "admin", "editor", "viewer"] as const) {
    const page = await mount(role);
    const trash = [...document.querySelectorAll<HTMLButtonElement>('button[aria-label^="Eliminar "]')];
    assert.equal(trash.length, role === "owner" ? 1 : 0);
    if (role === "owner") assert.equal(trash[0].getAttribute("aria-label"), "Eliminar Documento equivocado");
    await page.click(document.getElementById("reception-tab-attention"));
    assert.equal(document.querySelectorAll('button[aria-label^="Eliminar "]').length, role === "owner" ? 1 : 0);
    if (role !== "owner") {
      await page.click(document.getElementById("reception-tab-eliminados"));
      await page.wait(() => !!document.querySelector('[data-testid="deleted-document-row"]'));
      assert.ok(page.button("Restaurar") === null);
      await page.act(async () => page.api().openPanel({ kind: "receipt", receiptId: "ready", list: "inbox" }));
      await page.wait(() => !!document.querySelector('[data-testid="receipt-current-facts"]'));
      assert.ok(document.querySelector('[data-testid="delete-document-menu"]') === null);
    }
    await cleanups.pop()!(); document.body.innerHTML = "";
  }
});

test("a held receipt keeps the size button enabled and names its delete action in both sizes", async () => {
  const page = await mount("owner", false, 0, false, ({ blurry }) => [{
    ...blurry, id: "held", attention: "read_budget_day", delete_available: true,
    bandeja_group: { group: "reading", reason: "reading", label: "reading", draft_id: null, version: null },
  }]);
  await page.act(async () => page.api().openPanel({ kind: "receipt", receiptId: "held", list: "inbox" }));
  await page.wait(() => !!document.querySelector('[data-testid="dossier-size"]'));
  const size = document.querySelector<HTMLButtonElement>('[data-testid="dossier-size"]')!;
  const discard = () => document.querySelector<HTMLButtonElement>('[data-testid="receipt-review-footer"] button[aria-label="Eliminar documento"]');
  assert.equal(size.disabled, false);
  assert.equal(discard()?.textContent, "Eliminar documento");
  await page.click(size);
  assert.equal(discard()?.textContent, "");
  assert.ok(discard()?.querySelector("svg"));
});

test("the row trash follows the server's delete_available: a read the limit holds keeps it, a read in progress and an approval in flight do not", async () => {
  await mount("owner", false, 0, false, ({ ready, blurry }) => [
    { ...blurry, id: "held", title: "Documento retenido", merchant: "Documento retenido", filename: "Documento retenido", status: "needs_attention", attention: "read_budget_day", delete_available: true, bandeja_group: { group: "reading", reason: "reading", draft_id: null, version: null } },
    { ...ready, id: "accepting", title: "Documento aceptandose", merchant: "Documento aceptandose", delete_available: false, bandeja_group: { group: "listo", reason: null, draft_id: null, version: null } },
  ]);
  const trash = () => [...document.querySelectorAll<HTMLButtonElement>('button[aria-label^="Eliminar "]')].map(node => node.getAttribute("aria-label"));
  assert.deepEqual(trash().sort(), ["Eliminar Documento equivocado", "Eliminar Documento retenido"]);
});

test("a Todos row puts Abrir next to its content and the trash last, at the far right", async () => {
  await mount();
  const row = [...document.querySelectorAll('[data-testid="reception-row"]')].find(node => node.textContent?.includes("Documento equivocado"))!;
  const controls = [...row.querySelectorAll("button")].map(button => button.getAttribute("aria-label") ?? button.textContent?.trim());
  assert.deepEqual(controls.slice(-2), ["Abrir", "Eliminar Documento equivocado"]);
});

test("delete asks with facts, starts on Cancel and Escape returns to the row", async () => {
  const page = await mount();
  const trash = document.querySelector<HTMLButtonElement>('button[aria-label="Eliminar Documento equivocado"]')!;
  trash.focus();
  await page.click(trash);
  await page.wait(() => document.activeElement?.textContent === "Cancelar");
  const dialog = document.querySelector('[role="alertdialog"]')!;
  assert.match(dialog.textContent ?? "", /¿Eliminar este documento\?/);
  assert.match(dialog.textContent ?? "", /Contraparte.*Fecha.*Total.*Archivo.*Estado/);
  assert.ok(page.button("Ver documento", dialog));
  await page.act(async () => { document.activeElement?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })); });
  await page.wait(() => !document.querySelector('[role="alertdialog"]'));
  assert.equal(page.calls.length, 0);
  assert.ok(document.activeElement === trash);
});

// The row's status and group are set against the label: the dialog reads the label alone.
for (const [label, word] of [["reading", "Leyendo…"], ["cant_read", "No se pudo leer"], ["needs_attention", "Necesita atención"], ["ready", "Listo para aceptar"], ["accepted", "Aceptado"]] as const) {
  test(`the row's delete dialog names the server's Bandeja label: ${label}`, async () => {
    const page = await mount("owner", false, 0, false, ({ ready }) => [{ ...ready, id: "labelled", title: "Documento rotulado", merchant: "Documento rotulado", status: "needs_attention", delete_available: true, bandeja_group: { group: "attention", reason: "missing_ncf", label, draft_id: null, version: null } }]);
    await page.click(document.querySelector<HTMLButtonElement>('button[aria-label="Eliminar Documento rotulado"]'));
    await page.wait(() => !!document.querySelector('[role="alertdialog"]'));
    const state = [...document.querySelectorAll('[role="alertdialog"] [data-testid="document-delete-facts"] dl > div')].find(row => row.querySelector("dt")?.textContent === "Estado");
    assert.equal(state?.querySelector("dd")?.textContent, word);
  });
}

test("a row the server gave no label has no Estado line: the web makes up no word", async () => {
  const page = await mount("owner", false, 0, false, ({ ready }) => [{ ...ready, id: "unlabelled", title: "Documento sin rótulo", merchant: "Documento sin rótulo", status: "needs_attention", delete_available: true, bandeja_group: { group: "attention", reason: "missing_ncf", label: null, draft_id: null, version: null } }]);
  await page.click(document.querySelector<HTMLButtonElement>('button[aria-label="Eliminar Documento sin rótulo"]'));
  await page.wait(() => !!document.querySelector('[role="alertdialog"]'));
  assert.deepEqual([...document.querySelectorAll('[role="alertdialog"] [data-testid="document-delete-facts"] dt')].map(term => term.textContent), ["Contraparte", "Fecha", "Total", "Archivo"]);
});

test("a nameless document's delete dialog renders absent facts with the empty value", async () => {
  const page = await mount("owner", false, 0, false, ({ ready }) => [{ ...ready, title: null, merchant: null, occurred_on: null, amount: null, filename: null, delete_available: true }]);
  await page.click(document.querySelector('button[aria-label="Eliminar Documento"]'));
  const facts = document.querySelector('[role="alertdialog"] [data-testid="document-delete-facts"]')!;
  assert.deepEqual([...facts.querySelectorAll("dd")].slice(0, 4).map(value => value.textContent), ["Sin dato", "Sin dato", "-Sin dato", "Sin dato"]);
});

test("Ver documento opens the existing review and pins the confirmation bar", async () => {
  const page = await mount();
  await page.click(document.querySelector('button[aria-label="Eliminar Documento equivocado"]'));
  await page.click(page.button("Ver documento", document.querySelector('[role="alertdialog"]')!));
  await page.wait(() => !!document.querySelector('[data-testid="document-delete-bar"]'));
  assert.equal(page.api().panel.kind, "receipt");
  assert.equal(document.querySelectorAll('[role="alertdialog"]').length, 0);
  assert.equal(document.querySelectorAll('[data-testid="receipt-original-source"]').length, 1);
  await page.click(page.button("Cancelar", document.querySelector('[data-testid="document-delete-bar"]')!));
  assert.ok(document.querySelector('[data-testid="document-delete-bar"]') === null);
});

test("Más offers deletion for a ready document with the same dialog and no viewer link", async () => {
  const page = await mount();
  await page.act(async () => page.api().openPanel({ kind: "receipt", receiptId: "ready", list: "inbox" }));
  await page.wait(() => !!document.querySelector('[data-testid="delete-document-menu"]'));
  await page.click(document.querySelector('[data-testid="receipt-more"] > button'));
  await page.click(document.querySelector('[data-testid="delete-document-menu"]'));
  const dialog = document.querySelector('[role="alertdialog"]')!;
  assert.ok(dialog);
  assert.ok(page.button("Ver documento", dialog) === null);
});

test("Más leaves Agregar nota out while the workspace reports typed notes off", async () => {
  const page = await mount();
  const ready = await page.source.receipt("ready");
  await page.act(async () => page.api().openPanel({ kind: "draft", draftId: ready.draft_id!, list: "inbox" }));
  await page.wait(() => !!document.querySelector('[data-testid="delete-document-menu"]'));
  await page.click(document.querySelector<HTMLButtonElement>('[data-testid="receipt-more"] > button'));
  const rows = [...document.getElementById("receipt-more-panel")!.querySelectorAll<HTMLButtonElement>('[role^="menuitem"]')];
  assert.deepEqual(rows.map(row => row.firstChild?.nextSibling?.textContent), ["PersonalNo cuenta en los totales del negocio.", "VentaPásalo al Reporte 607.", "Eliminar documento"]);
});

test("Más is one menu: Agregar nota, then Personal and Venta, then Eliminar documento last in red, a line between groups, every row 44px with its icon", async () => {
  const page = await mount("owner", false, 0, false, () => [], false, true);
  const ready = await page.source.receipt("ready");
  await page.act(async () => page.api().openPanel({ kind: "draft", draftId: ready.draft_id!, list: "inbox" }));
  await page.wait(() => !!document.querySelector('[data-testid="delete-document-menu"]'));
  const trigger = document.querySelector<HTMLButtonElement>('[data-testid="receipt-more"] > button')!;
  assert.equal(trigger.getAttribute("aria-haspopup"), "menu");
  await page.click(trigger);
  const menu = document.getElementById("receipt-more-panel")!;
  assert.equal(menu.getAttribute("role"), "menu");
  assert.deepEqual([...menu.children].map(node => node.getAttribute("role")), ["menuitem", "separator", "menuitemcheckbox", "menuitemcheckbox", "separator", "menuitem"]);
  const rows = [...menu.querySelectorAll<HTMLButtonElement>('[role^="menuitem"]')];
  assert.deepEqual(rows.map(row => row.firstChild?.nextSibling?.textContent), ["Agregar nota", "PersonalNo cuenta en los totales del negocio.", "VentaPásalo al Reporte 607.", "Eliminar documento"]);
  for (const row of rows) {
    assert.ok(row.className.includes("min-h-11"), `${row.textContent} is 44px high`);
    assert.equal(row.firstElementChild?.tagName.toLowerCase(), "svg", `${row.textContent} starts with its icon`);
  }
  assert.ok(rows[3].className.includes("text-[#9e2f39]"), "delete reads red");
  assert.ok(document.activeElement === rows[0], "opening the menu focuses its first row");
  await page.act(async () => { rows[0].dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true })); });
  assert.ok(document.activeElement === rows[1], "arrow keys walk the rows");
  await page.act(async () => { rows[1].dispatchEvent(new KeyboardEvent("keydown", { key: "End", bubbles: true })); });
  assert.ok(document.activeElement === rows[3]);
  await page.act(async () => { rows[3].dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true })); });
  assert.ok(document.activeElement === rows[0], "and wrap around");
  assert.ok(!/Pendiente del contador|Esperando al contable|Sin responder/.test(menu.textContent ?? ""), menu.textContent ?? "");
  await page.click(rows[3]);
  assert.ok(document.querySelector('[role="alertdialog"]'), "delete still asks first");
  assert.equal(page.calls.length, 0);
});

test("a failed delete retries its action key and the deleted document leaves Todos", async () => {
  const page = await mount("owner", true);
  await page.click(document.querySelector('button[aria-label="Eliminar Documento equivocado"]'));
  await page.click(page.button("Eliminar", document.querySelector('[role="alertdialog"]')!));
  await page.wait(() => !!document.querySelector('[data-testid="confirm-dialog-error"]'));
  await page.click(page.button("Eliminar", document.querySelector('[role="alertdialog"]')!));
  await page.wait(() => !document.querySelector('[role="alertdialog"]'));
  assert.equal(page.calls.length, 2);
  assert.equal(page.calls[0].key, page.calls[1].key);
  await page.wait(() => document.querySelectorAll('[data-testid="reception-row"]').length === 3);
});

test("Eliminados uses the server count, lists provenance and restores with a Ver toast", async () => {
  const page = await mount();
  const tab = document.getElementById("reception-tab-eliminados")!;
  assert.match(tab.textContent ?? "", /11/);
  await page.click(tab);
  const row = document.querySelector('[data-testid="deleted-document-row"]')!;
  assert.match(row.textContent ?? "", /Documento eliminado.*Por resolver.*María Pérez/);
  await page.click(page.button("Restaurar", row));
  await page.wait(() => !document.querySelector('[data-testid="deleted-document-row"]'));
  assert.deepEqual(page.restores, ["deleted"]);
  assert.match(document.body.textContent ?? "", /Documento restaurado en la Bandeja\./);
  await page.click(document.getElementById("reception-tab-all"));
  await page.wait(() => !!document.querySelector('button[aria-label="Eliminar Documento eliminado"]'));
  await page.click(page.button("Ver"));
  await page.wait(() => page.api().panel.kind === "receipt");
});


test("an exact repeat upload says it is deleted and offers the owner's restore", async () => {
  const page = await mount();
  await page.act(async () => page.api().actions.create.find(action => action.id === "upload_receipt")!.run());
  await page.wait(() => !!document.querySelector('input[type="file"]'));
  const input = document.querySelector<HTMLInputElement>('input[type="file"]')!;
  Object.defineProperty(input, "files", { configurable: true, value: [new File(["synthetic pdf"], "wrong.pdf", { type: "application/pdf" })] });
  await page.act(async () => input.dispatchEvent(new Event("change", { bubbles: true })));
  await page.wait(() => !!document.querySelector('[data-testid="receipt-upload-deleted-fold"]'));
  await page.click(document.querySelector<HTMLButtonElement>('[data-testid="receipt-upload-deleted-fold"] button[aria-expanded="false"]'));
  await page.wait(() => document.querySelector('[data-testid="receipt-upload-row"]')?.textContent?.includes("Eliminado antes") === true);
  const row = document.querySelector('[data-testid="receipt-upload-row"]')!;
  await page.click(page.button("Restaurar", row));
  await page.wait(() => !document.querySelector('[data-testid="receipt-upload-deleted-fold"]'));
  assert.deepEqual(page.restores, ["deleted"]);
});


test("Eliminados restores a standalone note draft to its server attention row", async () => {
  const page = await mount("owner", false, 1);
  await page.click(document.getElementById("reception-tab-eliminados"));
  const noteRow = () => [...document.querySelectorAll('[data-testid="deleted-document-row"]')].find(row => row.textContent?.includes("Documento anotado"));
  await page.wait(() => !!noteRow());
  await page.click(page.button("Restaurar", noteRow()!));
  await page.wait(() => !noteRow());
  assert.deepEqual(page.restores, ["deleted-note"]);
  await page.click(document.getElementById("reception-tab-attention"));
  await page.wait(() => !!document.querySelector('button[aria-label="Eliminar Documento anotado"]'));
  await page.click(document.getElementById("reception-tab-all"));
  assert.ok(document.querySelector('button[aria-label="Eliminar Documento anotado"]'));
});


test("an older deleted note beyond the first server page can be found and restored", async () => {
  const page = await mount("owner", false, 51);
  await page.click(document.getElementById("reception-tab-eliminados"));
  await page.wait(() => document.querySelectorAll('[data-testid="deleted-document-row"]').length > 0);
  await page.click(page.button("3"));
  const oldest = () => [...document.querySelectorAll('[data-testid="deleted-document-row"]')].find(row => row.textContent?.includes("Documento antiguo"));
  await page.wait(() => !!oldest());
  assert.deepEqual(page.captureOffsets, [0, 50]);
  await page.click(page.button("Restaurar", oldest()!));
  await page.wait(() => !oldest());
  assert.deepEqual(page.restores, ["deleted-note-50"]);
  await page.click(document.getElementById("reception-tab-all"));
  await page.wait(() => !!document.querySelector('button[aria-label="Eliminar Documento antiguo"]'));
});


test("the dialog preview renders the source through a CSP-safe data URL", async () => {
  const page = await mount();
  await page.click(document.querySelector('button[aria-label="Eliminar Documento equivocado"]'));
  const preview = () => document.querySelector<HTMLImageElement>('[data-testid="document-delete-facts"] img');
  await page.wait(() => !!preview());
  assert.equal(preview()!.getAttribute("src"), `data:image/png;base64,${PREVIEW_PNG}`);
  assert.equal(preview()!.width, 64);
  assert.equal(preview()!.height, 80);
});

for (const kind of ["draft", "receipt"] as const) {
  test(`the ${kind} dossier delete menu keeps its dark hover on the Danger tint`, async () => {
    const page = await mount();
    const ready = await page.source.receipt("ready");
    assert.ok(ready.draft_id);
    await page.act(async () => page.api().openPanel(kind === "receipt"
      ? { kind: "receipt", receiptId: ready.id, list: "inbox" }
      : { kind: "draft", draftId: ready.draft_id!, list: "inbox" }));
    await page.wait(() => !!document.querySelector('[data-testid="delete-document-menu"]'));
    await page.click(document.querySelector('[data-testid="receipt-more"] > button'));
    const menuItem = document.querySelector<HTMLButtonElement>('[data-testid="delete-document-menu"]')!;
    assert.ok(menuItem.classList.contains("hover:bg-[#f6dfe0]/50"), "keep the light hover treatment");
    assert.ok(menuItem.classList.contains("dark:hover:bg-[#ec9aa0]/10"), "dark hover must not inherit the light fill behind the Danger label");
  });

  test(`restoring an open ${kind} dossier updates the same panel and the toast Ver keeps it editable`, async () => {
    const page = await mount("owner", false, 1, true);
    await page.act(async () => page.api().openPanel(kind === "receipt"
      ? { kind: "receipt", receiptId: "deleted", list: "inbox" }
      : { kind: "draft", draftId: "deleted-note", list: "inbox" }));
    await page.wait(() => !!page.button("Restaurar"));
    const frame = document.querySelector('[data-testid="business-record-review"]');
    const fields = document.querySelector('[data-testid="receipt-current-facts"]');
    assert.ok(frame);
    assert.ok(fields);
    assert.equal(page.button("Aceptar") === null, true, "a deleted record offers Restaurar, never an Aceptar that cannot run");
    assert.ok(fields.querySelector('button[aria-label^="Editar detalles"]') === null);

    await page.click(page.button("Restaurar"));

    assert.equal(page.button("Restaurar") === null, true, "Restaurar must disappear after the current dossier reloads");
    assert.ok(document.querySelector('[data-testid="business-record-review"]') === frame);
    assert.equal(page.api().panel.kind, kind);
    assert.equal(page.button("Aceptar")?.disabled, false);
    assert.ok(fields.querySelector('button[aria-label^="Editar detalles"]'));
    await page.click(page.button("Ver", document.querySelector('[data-testid="toast-viewport"]')!));
    assert.ok(document.querySelector('[data-testid="business-record-review"]') === frame);
    assert.ok(page.button("Restaurar") === null);
    assert.equal(page.button("Aceptar")?.disabled, false);
    await page.click(fields.querySelector<HTMLButtonElement>('button[aria-label^="Editar detalles"]'));
    assert.ok(fields.querySelector('[data-row-open]'));
  });
}

// The dossier's delete dialog follows the row's rule: the server's label or no Estado line at all.
for (const kind of ["draft", "receipt"] as const) {
  for (const [label, terms, word] of [["needs_attention", ["Emisor", "Fecha", "Total", "Archivo", "Estado"], "Necesita atención"], [null, ["Emisor", "Fecha", "Total", "Archivo"], undefined]] as const) {
    test(`the ${kind} dossier delete dialog reads the server's Bandeja label alone: ${label ?? "none sent"}`, async () => {
      dossierLabel = label;
      const page = await mount("owner", false, 0, false, ({ ready }) => [{ ...ready, id: "labelled", title: "Documento rotulado", merchant: "Documento rotulado", status: "needs_attention", delete_available: true, bandeja_group: { group: "attention", reason: "missing_ncf", label, draft_id: ready.draft_id, version: 1 } }]);
      const ready = await page.source.receipt("labelled");
      await page.act(async () => page.api().openPanel(kind === "receipt"
        ? { kind: "receipt", receiptId: ready.id, list: "inbox" }
        : { kind: "draft", draftId: ready.draft_id!, list: "inbox" }));
      await page.wait(() => !!document.querySelector('[data-testid="delete-document-menu"]'));
      await page.click(document.querySelector('[data-testid="receipt-more"] > button'));
      await page.click(document.querySelector('[data-testid="delete-document-menu"]'));
      const rows = [...document.querySelectorAll('[role="alertdialog"] [data-testid="document-delete-facts"] dl > div')];
      assert.deepEqual(rows.map(row => row.querySelector("dt")?.textContent), terms);
      assert.equal(rows.find(row => row.querySelector("dt")?.textContent === "Estado")?.querySelector("dd")?.textContent, word);
    });
  }
}

for (const [label, word] of [["cant_read", "No se pudo leer"], [null, undefined]] as const) {
  test(`a receipt with no draft opens its delete dialog on the server's Bandeja label alone: ${label ?? "none sent"}`, async () => {
    const page = await mount("owner", false, 0, false, ({ blurry }) => [{ ...blurry, id: "undrafted", title: "Documento sin borrador", merchant: "Documento sin borrador", filename: "Documento sin borrador", delete_available: true, bandeja_group: { group: "attention", reason: "unreadable", label, draft_id: null, version: null } }]);
    await page.act(async () => page.api().openPanel({ kind: "receipt", receiptId: "undrafted", list: "inbox" }));
    const footerDelete = () => document.querySelector<HTMLButtonElement>('button[aria-label="Eliminar documento"]');
    await page.wait(() => !!footerDelete());
    await page.click(footerDelete());
    const rows = [...document.querySelectorAll('[role="alertdialog"] [data-testid="document-delete-facts"] dl > div')];
    assert.ok(rows.length);
    assert.equal(rows.some(row => row.querySelector("dt")?.textContent === "Estado"), label !== null);
    assert.equal(rows.find(row => row.querySelector("dt")?.textContent === "Estado")?.querySelector("dd")?.textContent, word);
  });
}

for (const kind of ["draft", "receipt"] as const) {
  test(`the ${kind} dossier Más delete closes the panel after server success`, async () => {
    const page = await mount();
    const ready = await page.source.receipt("ready");
    assert.ok(ready.draft_id);
    await page.act(async () => page.api().openPanel(kind === "receipt"
      ? { kind: "receipt", receiptId: ready.id, list: "inbox" }
      : { kind: "draft", draftId: ready.draft_id!, list: "inbox" }));
    await page.wait(() => !!document.querySelector('[data-testid="delete-document-menu"]'));
    await page.click(document.querySelector('[data-testid="receipt-more"] > button'));
    await page.click(document.querySelector('[data-testid="delete-document-menu"]'));
    await page.click(page.button("Eliminar", document.querySelector('[role="alertdialog"]')!));
    await page.wait(() => page.api().panel.kind === "inbox");
    assert.ok(document.querySelector('[data-testid="business-record-review"]') === null);
    assert.ok(document.querySelector('[data-testid="delete-document-bar"]') === null);
    assert.ok(document.querySelector('[role="alertdialog"]') === null);
    assert.equal(page.calls[0].id, ready.draft_id);

  });
}

test("Eliminados lines each row up with its headers: who on one line, when on its own quiet line, and the actions as one group", async () => {
  const page = await mount();
  await page.click(document.getElementById("reception-tab-eliminados"));
  const row = document.querySelector('[data-testid="deleted-document-row"]')!;
  const headers = [...document.querySelectorAll('[data-testid="deleted-columns"] > span')];
  assert.deepEqual(headers.map(header => header.textContent), ["Contenido", "Estaba en", "Eliminado por", "Borrado definitivo", "Acciones"]);
  assert.equal(row.children.length, headers.length, "every header has its cell");
  const actor = row.querySelector('[data-testid="deleted-actor"]')!;
  assert.deepEqual([...actor.children].map(line => line.tagName), ["SPAN", "TIME"], "the name and the time are two lines");
  assert.equal(actor.children[0].textContent, "María Pérez");
  assert.equal(actor.children[1].getAttribute("datetime"), "2026-11-12T10:00:00Z");
  assert.doesNotMatch(actor.textContent ?? "", /·/);
  const actions = row.lastElementChild!;
  assert.deepEqual([...actions.querySelectorAll("button")].map(button => button.getAttribute("aria-label") ?? button.textContent), ["Ver", "Restaurar", "Borrar definitivamente Documento eliminado"]);
  assert.equal(actions.querySelector('[data-testid="purge-document"]')!.textContent, "", "the hidden action is an icon at the far right, so showing it moves nothing");
});

test("the reading notice keeps its place on Eliminados, so the list under it does not move between tabs", async () => {
  const page = await mount("owner", false, 0, false, () => [], true);
  const notice = () => document.querySelector('[data-testid="receipt-reading-notice"]');
  await page.wait(() => !!notice());
  const onTodos = notice();
  await page.click(document.getElementById("reception-tab-eliminados"));
  await page.wait(() => !!document.querySelector('[data-testid="deleted-document-row"]'));
  assert.ok(notice() === onTodos, "the same notice stays mounted, with no second read of the setting");
});

test("Eliminados counts down on the server's calendar day and shows the date after it passes", async () => {
  const { formatTimestamp } = await import("@/components/business-app/business-format");
  function deadlineIn(days: number) {
    const date = new Date();
    date.setDate(date.getDate() + days);
    date.setHours(14, 5, 0, 0);
    return date.toISOString();
  }
  const expired = deadlineIn(-1);
  const entries = [
    { id: "expired", purgeAt: expired, label: `Borrado definitivo el ${formatTimestamp(expired, "es-419")}`, restore: false, lastDay: false },
    { id: "due-today", purgeAt: deadlineIn(0), label: "Borrado definitivo hoy", restore: true, lastDay: true },
    { id: "future", purgeAt: deadlineIn(2), label: "Borrado definitivo en 2 días", restore: true, lastDay: false },
  ];
  const page = await mount("owner", false, 0, false, ({ blurry }) => entries.map(({ id, purgeAt, restore }) => ({
    ...blurry, id, title: id, merchant: id, status: "dismissed", delete_available: false, restore_available: restore,
    deleted: { actor: { actor_id: "ana", display_name: "Ana Peña", shown_as: "name" }, at: "2026-10-25T10:00:00Z", purge_at: purgeAt, key: id, previous_state: { state: "open", group: "attention" } },
    bandeja_group: { group: "eliminados", reason: null, label: null, draft_id: null, version: null },
  })));
  await page.click(document.getElementById("reception-tab-eliminados"));
  for (const { purgeAt, label, restore, lastDay } of entries) {
    const time = document.querySelector(`time[datetime="${purgeAt}"]`);
    assert.ok(time);
    assert.equal(time.textContent, label);
    assert.equal(time.getAttribute("data-last-day"), String(lastDay));
    assert.equal(!!page.button("Restaurar", time.closest("li")!), restore);
  }
  assert.equal(document.querySelector('[data-testid="deleted-list-help"]')?.textContent, "No cuentan en ningún total. Cada documento indica cuándo se borra definitivamente.");
});

test("Borrar definitivamente asks without Estado, retries its key and leaves no undo", async () => {
  const page = await mount("owner", true);
  await page.click(document.getElementById("reception-tab-eliminados"));
  const trigger = document.querySelector<HTMLButtonElement>('[data-testid="purge-document"]')!;
  assert.equal(trigger.getAttribute("aria-label"), "Borrar definitivamente Documento eliminado");
  trigger.focus();
  await page.click(trigger);
  await page.wait(() => document.activeElement?.textContent === "Cancelar");
  const dialog = document.querySelector('[role="alertdialog"]')!;
  assert.match(dialog.textContent ?? "", /¿Borrar definitivamente\?/);
  assert.equal(document.querySelector('[data-testid="confirm-dialog-confirm"]')!.textContent, "Borrar definitivamente");
  assert.match(dialog.textContent ?? "", /Contraparte.*Fecha.*Total.*Archivo/);
  assert.doesNotMatch(dialog.textContent ?? "", /Estado/);
  assert.match(dialog.textContent ?? "", /No se puede deshacer\. El archivo y sus datos se borran de Cuadrao\./);
  await page.act(async () => { document.activeElement?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })); });
  await page.wait(() => !document.querySelector('[role="alertdialog"]'));
  assert.equal(page.purges.length, 0);
  await page.click(trigger);
  await page.wait(() => !!document.querySelector('[role="alertdialog"]'));
  await page.click(document.querySelector<HTMLButtonElement>('[data-testid="confirm-dialog-confirm"]'));
  await page.wait(() => !!document.querySelector('[data-testid="confirm-dialog-error"]'));
  assert.match(document.querySelector('[data-testid="confirm-dialog-error"]')!.textContent ?? "", /No se pudo borrar definitivamente el documento/);
  await page.click(document.querySelector<HTMLButtonElement>('[data-testid="confirm-dialog-confirm"]'));
  await page.wait(() => !document.querySelector('[data-testid="deleted-document-row"]'));
  assert.equal(page.purges.length, 2);
  assert.equal(page.purges[0].key, page.purges[1].key);
  assert.equal(page.purges[0].id, "deleted");
  assert.match(document.body.textContent ?? "", /Documento borrado definitivamente\./);
  assert.ok(page.button("Deshacer") === null);
  assert.match(document.body.textContent ?? "", /Los documentos que elimines aparecerán aquí hasta que se borren definitivamente\./);
});

test("only the owner sees Borrar definitivamente", async () => {
  for (const role of ["admin", "editor", "viewer"] as const) {
    const page = await mount(role);
    await page.click(document.getElementById("reception-tab-eliminados"));
    await page.wait(() => !!document.querySelector('[data-testid="deleted-document-row"]'));
    assert.ok(document.querySelector('[data-testid="purge-document"]') === null);
    await cleanups.pop()!();
  }
});

test("restoring a document the expiry already purged says so", async () => {
  restorePurged = true;
  const page = await mount();
  await page.click(document.getElementById("reception-tab-eliminados"));
  const row = document.querySelector('[data-testid="deleted-document-row"]')!;
  await page.click(page.button("Restaurar", row));
  await page.wait(() => /Este documento ya se borró definitivamente\./.test(document.body.textContent ?? ""));
  await page.wait(() => !document.querySelector('[data-testid="deleted-document-row"]'));
  assert.doesNotMatch(document.body.textContent ?? "", /No se pudo restaurar/);
});
