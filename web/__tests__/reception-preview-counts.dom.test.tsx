import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessCapture, GrantedSpace, ListoApproval, ListoItem, ReceiptActivity, ReceiptActivityCounts, ReceiptSummary } from "@/lib/business-api";
import type { BusinessContextValue, BusinessPanelState } from "@/components/business-app/BusinessWorkspace";
import type { BusinessDataSource } from "@/components/business-app/business-data";

let cleanup = async () => {};
beforeAll(() => { GlobalRegistrator.register({ url: "http://localhost/biz", width: 1440, height: 1000 }); (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true; });
afterEach(async () => {
  await cleanup(); cleanup = async () => {};
  window.history.replaceState(null, "", "/biz");
  window.localStorage.clear();
  (await import("@/components/business-app/foundation/toasts")).clearToasts();
  (await import("@/components/layout/overlayStack")).resetOverlayStack();
  document.body.innerHTML = "";
});
afterAll(async () => { await GlobalRegistrator.unregister(); });

const OWNER_PERMISSIONS: GrantedSpace["permissions"] = ["read", "prepare", "approve", "manage", "assign_owner", "download", "export"];
const EDITOR_PERMISSIONS: GrantedSpace["permissions"] = ["read", "prepare", "download", "export"];

async function mount({ width = 1440, role = "owner", prepare = true, permissions, tweak = receipts => receipts, markRead, bar = false, approveListos, joinParts, onRestore, receiptsOnly = false, extraNotes = [], activity }: { approveListos?: BusinessDataSource["approveListos"]; joinParts?: BusinessDataSource["joinParts"]; onRestore?: (id: string) => void; width?: number; role?: GrantedSpace["role"]; prepare?: boolean; permissions?: GrantedSpace["permissions"]; tweak?: (receipts: ReceiptSummary[]) => ReceiptSummary[]; markRead?: (id: string, cursor: string) => Promise<ReceiptActivity>; bar?: boolean; receiptsOnly?: boolean; extraNotes?: BusinessCapture[]; activity?: Partial<ReceiptActivityCounts> } = {}) {
  (window as unknown as { happyDOM: { setViewport: (size: { width: number; height: number }) => void } }).happyDOM.setViewport({ width, height: 1000 });
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const { Plus } = await import("lucide-react");
  const { NO_CHANGES, WorkspaceChangesContext } = await import("@/components/business-app/workspace-changes");
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const Inbox = (await import("@/components/business-app/BusinessInboxPanel")).default;
  const BusinessHeader = (await import("@/components/business-app/foundation/BusinessHeader")).default;
  const source = (await import("@/components/business-app/fixture-data")).createFixtureBusinessDataSource({ chatAvailable: false });
  const i18n = (await import("i18next")).default.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: (await import("@/public/locales/es-419/common.json")).default } }, interpolation: { escapeValue: false } });
  const seed = (await source.receipts("all"))[0];
  let receipts: ReceiptSummary[] = tweak([
    { ...seed, id: "review-receipt", title: "Recibo admitido", merchant: "Recibo admitido", bandeja: { por_revisar: true, leyendo: false, con_problema: false }, bandeja_group: { group: "attention", reason: "missing_ncf", label: "needs_attention", draft_id: "draft-review", version: 2 } },
    { ...seed, id: "reading-receipt", title: "Recibo en lectura", merchant: "Recibo en lectura", status: "queued", bandeja: { por_revisar: false, leyendo: true, con_problema: false }, bandeja_group: { group: "reading", reason: "reading", label: "reading", draft_id: null, version: null } },
    { ...seed, id: "problem-receipt", title: "Recibo con problema", merchant: "Recibo con problema", status: "needs_attention", bandeja: { por_revisar: false, leyendo: false, con_problema: true }, bandeja_group: { group: "attention", reason: "unreadable", label: "cant_read", draft_id: null, version: null } },
    ...["uno", "dos", "tres"].map((name, index) => ({ ...seed, id: `listo-${name}`, title: `Listo ${name}`, merchant: `Listo ${name}`, bandeja: { por_revisar: true, leyendo: false, con_problema: false }, bandeja_group: { group: "listo" as const, reason: null, label: "ready" as const, draft_id: `draft-${name}`, version: index + 1 } })),
  ]);
  const notes: BusinessCapture[] = receiptsOnly ? [] : [{ draft_id: "admitted-note", source_id: "note-source", version: 1, revision: 1, text: "Nota admitida", received_at: seed.received_at, review_state: "open", bandeja_group: { group: "attention", reason: "not_read", label: "needs_attention", draft_id: "admitted-note", version: 1 } }, ...extraNotes];
  const emails = receiptsOnly ? [] : (await source.emailDeliveries()).filter(email => email.id === "email-boletin" || email.id === "email-estacion");
  assert.equal(emails.length, receiptsOnly ? 0 : 2);
  const globalActivity = { reading_count: 92, unread_count: 94, presentation: "unread" as const, pending_review_count: 95, ready_to_review_count: 91, bandeja_attention_count: 96, bandeja_listo_count: 97, ...activity };
  const chosen: GrantedSpace = { space_id: "count-business", grant_id: "count-grant", name: "Negocio sintético", role, capabilities: !prepare ? ["read"] : role === "owner" ? ["read", "prepare", "approve"] : ["read", "prepare"], permissions: permissions ?? (role === "owner" ? OWNER_PERMISSIONS : EDITOR_PERMISSIONS), access_seen: true };
  let uploads = 0;
  let reloads = 0;
  let listsChanged = 0;
  const announced = { counts: NO_CHANGES, changed: (what: readonly string[]) => { if (what.includes("lists")) listsChanged++; } };
  const opened: BusinessPanelState[] = [];
  let context: BusinessContextValue = { receivingChannels: { email: { available: true }, whatsapp: { available: true } },
    userId: "count-person", source: { ...source, receiptPage: async () => ({ items: receipts, activity: globalActivity }), ...(receiptsOnly ? { captures: async () => ({ items: [], has_more: false }) } : {}), ...(markRead ? { markReceiptRead: markRead } : {}), ...(approveListos ? { approveListos } : {}), ...(joinParts ? { joinParts } : {}),
      ...(onRestore ? { restoreDocument: async (id: string) => {
        onRestore(id);
        receipts = receipts.filter(row => row.id !== id);
        return { document_id: id, deleted: false, inbox_counts: globalActivity };
      } } : {}) },
    records: { workspace: await source.workspace(), inbox: receipts, notes, notesTruncated: false, emails, error: false, receiptActivity: globalActivity },
    spaces: [chosen], chosen, chooseBusiness: () => {}, markAccessSeen: async () => {}, revision: 0, reload: () => { reloads++; }, refresh: async () => "updated",
    period: { key: "all", from: "", to: null }, setPeriod: () => {}, panel: { kind: "inbox" }, openPanel: next => opened.push(next),
    actions: { create: role === "owner" && prepare ? [{ id: "upload_receipt", label: "Agregar", icon: Plus, run: () => { uploads++; } }] : [], composer: [], starterEntries: [] },
    bridge: null, attachedReceipt: null, clearAttachedReceipt: () => {}, emailRefresh: { refresh: () => {}, refreshing: false, stalled: false }, retrySources: () => {},
  };
  // The root on screen: a remount replaces it, so render, cleanup and the next remount reach the live one.
  const host = document.createElement("div"); document.body.append(host); let root = createRoot(host);
  const render = () => act(async () => { root.render(<I18nextProvider i18n={i18n}><BusinessContext.Provider value={context}><WorkspaceChangesContext.Provider value={announced}>{bar ? <header data-testid="top-bar"><BusinessHeader home={false} name={null} title="Bandeja" screen="inbox" /></header> : null}<Inbox /></WorkspaceChangesContext.Provider></BusinessContext.Provider></I18nextProvider>); });
  cleanup = async () => { await act(async () => root.unmount()); host.remove(); };
  await render();
  const settle = async (ready: () => boolean) => { for (let i = 0; i < 50; i++) { await act(async () => { await new Promise(resolve => setTimeout(resolve, 10)); }); if (ready()) return; } throw new Error(`Missing expected state: ${host.textContent}`); };
  await settle(() => host.querySelector('[data-testid="reception-row"], [data-testid="reception-empty"]') !== null);
  const click = async (node: HTMLElement | null | undefined) => { assert.ok(node); await act(async () => node.click()); };
  const tab = (key: string) => host.querySelector<HTMLButtonElement>(`#reception-tab-${key}`);
  const badge = (key: string) => tab(key)?.querySelector("span")?.textContent;
  const row = (name: string) => [...host.querySelectorAll<HTMLElement>('[data-testid="reception-row"]')].find(element => element.textContent?.includes(name));
  const remount = async () => { await act(async () => root.unmount()); root = createRoot(host); await act(async () => { root.render(<I18nextProvider i18n={i18n}><BusinessContext.Provider value={context}><Inbox /></BusinessContext.Provider></I18nextProvider>); }); await settle(() => host.querySelector('[data-testid="reception-row"]') !== null); };
  return { host, context, opened, remount, uploads: () => uploads, reloads: () => reloads, listsChanged: () => listsChanged, click, tab, badge, row, act, settle, async changeArrivals() { receipts = [...receipts.filter(receipt => receipt.id !== "review-receipt"), { ...receipts[0], id: "new-receipt", title: "Recibo sin admitir", merchant: "Recibo sin admitir" }]; context = { ...context, revision: context.revision + 1 }; await render(); await act(async () => { await new Promise(resolve => setTimeout(resolve, 100)); }); }, async demote(id: string) { receipts = receipts.map(receipt => receipt.id === id ? { ...receipt, bandeja_group: { group: "attention" as const, reason: "missing_ncf", label: "needs_attention" as const, draft_id: receipt.bandeja_group?.draft_id ?? null, version: 9 } } : receipt); context = { ...context, revision: context.revision + 1 }; await render(); } };
}

const rows = (page: Awaited<ReturnType<typeof mount>>) => [...page.host.querySelectorAll<HTMLElement>('[data-testid="reception-row"]')];
const reviewList = { scope: "inbox", receiptIds: ["listo-dos", "listo-tres", "listo-uno", "problem-receipt", "reading-receipt", "review-receipt"] };

for (const width of [1440, 390]) for (const role of ["owner", "accountant"] as const) test(`the live Bandeja renders Reception and ${role} actions at ${width}px`, async () => {
  // A desktop shell shows the top bar, which holds the one Agregar; a phone keeps Agregar in the Bandeja toolbar.
  const page = await mount({ width, role, bar: width >= 768 });
  const titles = [...page.host.querySelectorAll("h2")].filter(heading => heading.textContent === "Bandeja");
  assert.equal(titles.length, width < 768 ? 1 : 0, "desktop uses the existing Workspace header, phones retain the panel heading");
  const uploads = page.host.querySelectorAll<HTMLButtonElement>('[data-testid="business-primary-upload"]');
  assert.ok(uploads.length <= 1, "Agregar appears once");
  const upload = uploads[0] ?? null;
  if (upload) assert.ok(upload.closest(width < 768 ? '[data-testid="reception-add"]' : '[data-testid="top-bar"] [data-testid="add-menu-header"]'), width < 768 ? "a phone keeps Agregar in the toolbar" : "a wide screen keeps Agregar in the top bar");
  const review = page.host.querySelector<HTMLButtonElement>('[data-testid="business-primary-review"]');
  if (role === "owner") { assert.ok(upload); assert.ok(review === null); await page.click(upload); assert.equal(page.uploads(), 1); }
  else { assert.ok(upload === null); assert.ok(review); assert.equal(review.textContent, "Revisar documentos"); await page.click(review); assert.deepEqual(page.opened, [{ kind: "receipt", receiptId: "listo-dos", list: "inbox", reviewList }]); }
});

test("a read-only owner sees no Add capability in the live Bandeja", async () => {
  const page = await mount({ prepare: false });
  assert.ok(page.host.querySelector('[data-testid="business-primary-upload"]') === null);
  assert.ok(page.host.querySelector('[data-testid="business-primary-review"]') === null);
});

for (const [who, options] of [["an accountant", { role: "accountant" as const }], ["an owner who cannot add", { prepare: false }], ["a viewer", { role: "accountant" as const, prepare: false, permissions: ["read"] as GrantedSpace["permissions"] }]] as const) test(`${who} gets no menu in the Bandeja, and Exportar is not here`, async () => {
  const page = await mount(options);
  assert.ok(page.host.querySelector('[data-testid="reception-add"]') === null);
  assert.ok(page.host.querySelector('[data-testid="business-primary-upload"]') === null);
  assert.equal(page.host.textContent?.includes("Exportar registros"), false);
  assert.equal(page.host.textContent?.includes("Más acciones"), false);
});

test("the owner keeps Agregar and the forwarding address, on the top bar or on a phone, and the Bandeja has no Más acciones", async () => {
  const page = await mount({ bar: true });
  assert.ok(page.host.querySelector('[data-testid="reception-add"]') === null, "the toolbar does not repeat Agregar");
  const bar = page.host.querySelector('[data-testid="top-bar"] [data-testid="add-menu-header"]');
  assert.ok(bar?.querySelector('[data-testid="business-primary-upload"]'), "the top bar holds Agregar");
  await cleanup(); cleanup = async () => {};
  document.body.innerHTML = "";

  const phone = await mount({ width: 390 });
  assert.ok(phone.host.querySelector('[data-testid="reception-add"] [data-testid="business-primary-upload"]'));
  await phone.click(phone.host.querySelector<HTMLButtonElement>('[data-testid="reception-add"] button[aria-haspopup="menu"]'));
  await phone.settle(() => document.querySelector('[role="menu"]')?.textContent?.includes("recibos-7f3a9c21") === true);
  const items = [...document.querySelectorAll('[role="menu"] [role="menuitem"]')].map(item => item.textContent);
  assert.deepEqual(items, ["Copiar dirección de reenvío"]);
});

test("the Bandeja opens on Todos with its four tabs, and nothing else from the old design", async () => {
  const page = await mount({ tweak: receipts => receipts.map(receipt => ({ ...receipt, activity: { state: "ready" as const, unread: false, completion_cursor: "c" } })) });
  assert.deepEqual([...page.host.querySelectorAll('[role="tab"]')].map(tab => tab.id), ["reception-tab-all", "reception-tab-attention", "reception-tab-listos", "reception-tab-eliminados"]);
  assert.equal(page.tab("all")?.getAttribute("aria-selected"), "true");
  assert.equal(page.badge("all"), undefined, "Todos has no count");
  for (const word of ["En proceso", "Archivados", "Más acciones", "Vista previa"]) assert.equal(page.host.textContent?.includes(word), false, word);
  assert.equal(rows(page).length, 9, "six receipts, one note and two emails");
  assert.equal(rows(page).filter(row => row.getAttribute("data-unseen") === "true").length, 0, "nothing is seeded as unseen");
  assert.deepEqual([...page.host.querySelectorAll("#reception-list > div:first-child > span:not(.sr-only)")].map(cell => cell.textContent).filter(Boolean), ["Contenido", "Adjunto", "Canal", "Canal", "Estado", "Llegada"], "Monto, Moneda and Enviado por stay off; the second Canal is the heading the width swaps in");
});

const EMPTY_TITLE = { attention: "Nada por resolver", listos: "No hay documentos listos", eliminados: "No hay documentos eliminados" } as const;
const BUSINESSES: Record<string, Record<keyof typeof EMPTY_TITLE, (receipts: ReceiptSummary[]) => ReceiptSummary[]>> = {
  "no documents": { attention: () => [], listos: () => [], eliminados: () => [] },
  "documents in Todo": { attention: receipts => receipts.filter(receipt => receipt.bandeja_group?.group === "listo"), listos: receipts => receipts.filter(receipt => receipt.bandeja_group?.group !== "listo"), eliminados: receipts => receipts },
};

for (const [business, tweaks] of Object.entries(BUSINESSES)) for (const view of ["attention", "listos", "eliminados"] as const) test(`on a Business with ${business}, an empty ${view} tab shows its own title and offers no Ver todo`, async () => {
  const page = await mount({ tweak: tweaks[view], receiptsOnly: true });
  assert.equal(rows(page).length > 0, business === "documents in Todo");
  await page.click(page.tab(view));
  await page.settle(() => page.host.querySelector('[data-testid="reception-empty"]') !== null);
  const empty = page.host.querySelector('[data-testid="reception-empty"]');
  assert.equal(empty?.querySelector("h3")?.textContent, EMPTY_TITLE[view]);
  if (view === "attention") assert.equal(empty?.querySelector("p")?.textContent, "Cuando un documento necesite atención o no se pueda leer, aparece aquí.");
  assert.doesNotMatch(empty?.textContent ?? "", /Ver todo/, "Todas las fechas already widens the list; the empty tab adds no second way back");
});

test("the tab numbers are the server's, not a count of the rows loaded", async () => {
  const page = await mount();
  assert.deepEqual([page.badge("attention"), page.badge("listos")], ["96", "97"]);
  await page.click(page.tab("listos"));
  assert.deepEqual([page.badge("attention"), page.badge("listos")], ["96", "97"], "the active view does not move the numbers");
});

test("every row sits on the tab its server group names, so each tab shows as many rows as its number", async () => {
  // As the server counts this Business: Listos holds the three receipts and the note being approved; Por resolver holds two receipts, the open note and the email that brought nothing; the receipt and the email still being read are on Todos only.
  const accepting: BusinessCapture = { draft_id: "accepting-note", source_id: "accepting-source", version: 2, revision: 2, text: "Nota en aceptación", received_at: "2026-10-27T12:00:00Z", review_state: "accepting", bandeja_group: { group: "listo", reason: null, label: "ready", draft_id: null, version: null } };
  const page = await mount({ extraNotes: [accepting], activity: { bandeja_attention_count: 4, bandeja_listo_count: 4 } });
  assert.equal(rows(page).length, 10, "six receipts, two notes and two emails on Todos");
  for (const view of ["attention", "listos"] as const) {
    await page.click(page.tab(view));
    assert.equal(String(rows(page).length), page.badge(view), view);
  }
  assert.ok(page.row("Nota en aceptación"), "the note being approved is on Listos");
  await page.click(page.tab("attention"));
  assert.ok(page.row("Nota en aceptación") === undefined, "and not on Por resolver");
  assert.ok(page.row("Nota admitida"));
  const emails = () => rows(page).filter(row => row.getAttribute("data-kind") === "email").map(row => row.textContent?.includes("Boletín semanal") ? "boletin" : "other");
  assert.deepEqual(emails(), ["boletin"], "the email that brought nothing needs attention; the one being read does not");
  await page.click(page.tab("listos"));
  assert.deepEqual(emails(), [], "no email is Listos");
});

test("a receipt is unseen only when the server says its activity is unread, and never marks anything locally", async () => {
  const unread = (receipt: ReceiptSummary) => receipt.id === "review-receipt" ? { ...receipt, activity: { state: "ready" as const, unread: true, completion_cursor: "c1" } } : { ...receipt, activity: { state: "ready" as const, unread: false, completion_cursor: "c0" } };
  const page = await mount({ tweak: receipts => receipts.map(unread), markRead: async (_id, cursor) => ({ state: "ready", unread: false, completion_cursor: cursor }) });
  const dotted = () => rows(page).filter(row => row.getAttribute("data-unseen") === "true").map(row => row.textContent);
  assert.equal(dotted().length, 1);
  assert.match(dotted()[0] ?? "", /Recibo admitido/);
  await page.click(rows(page).find(row => row.textContent?.includes("Nota admitida"))!.querySelector<HTMLElement>("button"));
  assert.equal(dotted().length, 1, "opening a note marks nothing locally");
});

test("an open row keeps the server's unseen dot until the server says it was seen", async () => {
  const page = await mount({ tweak: receipts => receipts.map(receipt => ({ ...receipt, activity: { state: "ready" as const, unread: receipt.id === "review-receipt", completion_cursor: "c1" } })) });
  page.context.panel = { kind: "receipt", receiptId: "review-receipt", list: "inbox" };
  page.context.revision++;
  await page.remount();
  const open = page.row("Recibo admitido")!;
  assert.equal(open.getAttribute("aria-current"), "true");
  assert.equal(open.getAttribute("data-unseen"), "true", "opening alone is not the server's acknowledgement");
  assert.ok(open.querySelector('[class*="unseenDot"]'));
  page.context.records = { ...page.context.records, inbox: page.context.records.inbox!.map(receipt => ({ ...receipt, activity: { state: "ready" as const, unread: false, completion_cursor: "c1" } })) };
  page.context.source = { ...page.context.source, receiptPage: async () => ({ items: page.context.records.inbox!, activity: page.context.records.receiptActivity! }) };
  page.context.revision++;
  await page.remount();
  await page.settle(() => page.row("Recibo admitido")?.getAttribute("data-unseen") === "false");
  assert.equal(page.row("Recibo admitido")!.getAttribute("aria-current"), "true");
  assert.ok(page.row("Recibo admitido")!.querySelector('[class*="unseenDot"]') === null);
});

test("a receipt still being read never carries the dot, and each channel keeps its own word", async () => {
  const page = await mount({
    production: true,
    tweak: receipts => receipts.map(receipt => receipt.id === "reading-receipt"
      ? { ...receipt, channel: "email" as const, activity: { state: "reading" as const, unread: true, completion_cursor: null } }
      : receipt.id === "review-receipt" ? { ...receipt, channel: "whatsapp" as const, activity: { state: "ready" as const, unread: false, completion_cursor: "c" } } : { ...receipt, channel: "web" as const, activity: { state: "ready" as const, unread: false, completion_cursor: "c" } }),
  });
  const row = (name: string) => rows(page).find(item => item.textContent?.includes(name))!;
  assert.equal(row("Recibo en lectura").getAttribute("data-unseen"), "false");
  assert.equal(row("Recibo en lectura").querySelector('[data-testid="reception-channel"]')?.textContent, "Correo");
  assert.equal(row("Recibo admitido").querySelector('[data-testid="reception-channel"]')?.textContent, "WhatsApp");
  assert.equal(row("Recibo con problema").querySelector('[data-testid="reception-channel"]')?.textContent, "Carga web");
});

test("Canal shows one familiar channel or icon-only per-part channels with a tooltip", async () => {
  const page = await mount({ tweak: receipts => receipts.map(receipt => {
    const second = receipt.id === "review-receipt" ? "web" : receipt.id === "problem-receipt" ? "whatsapp" : null;
    return second ? { ...receipt, channel: "whatsapp", part_count: 2, part_origins: [
      { channel: "whatsapp", sent_by: null, display_fields: ["channel", "sent_by"] },
      { channel: second, sent_by: null, display_fields: second === "web" ? ["channel"] : [] },
    ] } : receipt;
  }) });
  const cell = (title: string) => page.row(title)?.querySelector<HTMLElement>('[data-testid="reception-channel"]');
  const same = cell("Recibo con problema");
  assert.equal(same?.textContent, "WhatsApp");
  assert.equal(same?.querySelectorAll("svg").length, 1);
  assert.equal(same?.querySelector('[role="group"]') === null, true);
  const mixed = cell("Recibo admitido")?.querySelector<HTMLElement>('[role="group"]');
  assert.equal(mixed?.textContent, "");
  assert.equal(mixed?.querySelectorAll("svg").length, 2);
  assert.equal(mixed?.tabIndex, 0);
  assert.equal(mixed?.getAttribute("aria-label"), "Parte 1 · WhatsApp, Parte 2 · Carga web");
  const { act } = await import("react");
  const { TOOLTIP_DELAY_MS } = await import("@/components/ui/Tooltip");
  await act(async () => {
    mixed?.dispatchEvent(new MouseEvent("mouseover", { bubbles: true }));
    await new Promise(resolve => setTimeout(resolve, TOOLTIP_DELAY_MS + 20));
  });
  assert.equal(document.querySelector('[role="tooltip"]')?.textContent, "Parte 1 · WhatsApp\nParte 2 · Carga web");
});

test("every row has one quiet Abrir, the row click does the same, and nothing else differs by state", async () => {
  const page = await mount();
  const buttons = () => rows(page).map(row => [...row.querySelectorAll("button")].at(-1)!);
  assert.deepEqual([...new Set(buttons().map(button => button.textContent))], ["Abrir"]);
  assert.equal(buttons().length, 9);
  const opened = async (name: string, press: (row: HTMLElement) => HTMLElement) => { page.opened.length = 0; await page.click(press(page.row(name)!)); return page.opened.at(-1); };
  const abrir = (row: HTMLElement) => [...row.querySelectorAll<HTMLElement>("button")].at(-1)!;
  const cell = (row: HTMLElement) => row.querySelector<HTMLElement>('[data-testid="reception-channel"]')!;
  for (const [name, target] of [
    ["Recibo admitido", { kind: "receipt", receiptId: "review-receipt", list: "inbox" }],
    ["Recibo en lectura", { kind: "receipt", receiptId: "reading-receipt", list: "inbox" }],
    ["Recibo con problema", { kind: "receipt", receiptId: "problem-receipt", list: "inbox" }],
    ["Nota admitida", { kind: "draft", draftId: "admitted-note", list: "inbox" }],
  ] as const) {
    assert.deepEqual(await opened(name, abrir), { ...target, reviewList }, `Abrir on ${name}`);
    assert.deepEqual(await opened(name, cell), { ...target, reviewList }, `the row click on ${name}`);
  }
});

const settings = (page: Awaited<ReturnType<typeof mount>>) => page.click(page.host.querySelector<HTMLElement>('button[aria-label="Opciones de vista"]'));
const toggleSender = (page: Awaited<ReturnType<typeof mount>>) => page.click([...document.querySelectorAll("label")].find(label => label.textContent === "Enviado por")!.querySelector("input"));
const senderCells = (page: Awaited<ReturnType<typeof mount>>) => page.host.querySelectorAll('[data-testid="reception-sender"]').length;
const filterSender = async (page: Awaited<ReturnType<typeof mount>>, name: string) => {
  await page.click([...page.host.querySelectorAll<HTMLElement>("button")].find(button => button.textContent === "Filtros"));
  await page.click([...document.querySelectorAll<HTMLElement>('[role="tablist"][aria-orientation="vertical"] button')].find(button => button.textContent === "Enviado por"));
  await page.click([...document.querySelectorAll("label")].find(label => label.textContent?.includes(name))!.querySelector("input"));
  await page.click([...document.querySelectorAll<HTMLElement>("button")].find(button => button.textContent === "Aplicar"));
};

test("Enviado por is off by default, still offered, and filtering by it works either way", async () => {
  const page = await mount();
  assert.equal(senderCells(page), 0, "off for a person with no saved choice");
  await filterSender(page, "noticias@proveedor.example");
  assert.deepEqual(rows(page).map(row => row.textContent?.includes("Boletín semanal")), [true], "the filter works with the column off");
  await settings(page);
  await toggleSender(page);
  assert.equal(senderCells(page), 1);
  assert.equal(page.host.querySelector('[data-testid="reception-sender"]')?.textContent, "noticias@proveedor.example");
});

test("a Business that only uploads lists who uploaded in Enviado por and filters by them", async () => {
  const uploader = (id: string, display_name: string) => ({ id: `member:${id}`, kind: "member" as const, person: { display_name, email: null, shown_as: "name" as const } });
  const page = await mount({ receiptsOnly: true, tweak: receipts => receipts.map(receipt => ({ ...receipt, channel: "web" as const, email_delivery_ids: [], sent_by: receipt.id === "problem-receipt" ? uploader("lucia", "Lucía Marte") : uploader("marta", "Marta Polanco") })) });
  await page.click([...page.host.querySelectorAll<HTMLElement>("button")].find(button => button.textContent === "Filtros"));
  await page.click([...document.querySelectorAll<HTMLElement>('[role="tablist"][aria-orientation="vertical"] button')].find(button => button.textContent === "Enviado por"));
  const offered = [...document.querySelectorAll('[role="tabpanel"] label')].map(label => label.textContent).filter(text => /Lucía|Marta/.test(text ?? ""));
  assert.deepEqual(offered, ["Lucía Marte", "Marta Polanco"], "one entry per uploader, by the server's id");
  await page.click([...document.querySelectorAll<HTMLElement>("button")].find(button => button.textContent === "Aplicar"));
  await filterSender(page, "Lucía Marte");
  assert.deepEqual(rows(page).map(row => row.textContent?.includes("Recibo con problema")), [true]);
  await settings(page);
  await toggleSender(page);
  assert.equal([...page.host.querySelectorAll("#reception-list > div:first-child > span")].some(cell => cell.textContent === "Enviado por"), true, "the column is named Enviado por");
  assert.equal(page.host.querySelector('[data-testid="reception-sender"]')?.textContent, "Lucía Marte");
});

test("the tabs own status: Filtros adds nothing for a tab and the four tabs stay fixed", async () => {
  const page = await mount();
  for (const key of ["attention", "listos", "all"]) {
    await page.click(page.tab(key));
    assert.equal(page.host.querySelector('[data-testid="reception-filter-chips"]')?.textContent, "", "a tab adds no chip");
    assert.equal([...page.host.querySelectorAll("button")].find(button => button.textContent?.includes("Filtros"))?.textContent, "Filtros", "a tab adds no count");
  }
  await page.click([...page.host.querySelectorAll<HTMLElement>("button")].find(button => button.textContent === "Filtros"));
  assert.deepEqual([...document.querySelectorAll('[role="tablist"][aria-orientation="vertical"] button')].map(button => button.textContent), ["Canal", "Enviado por"]);
  assert.equal(page.host.querySelectorAll('[role="tab"][id^="reception-tab-"]').length, 4);
});

const LABELS = [
  ["Recibo en lectura", "reading", "Leyendo…", "neutral"],
  ["Recibo con problema", "cant_read", "No se pudo leer", "attention"],
  ["Recibo admitido", "needs_attention", "Necesita atención", "caution"],
  ["Listo uno", "ready", "Listo para aceptar", "toAccept"],
  ["Recibo aceptado", "accepted", "Aceptado", "approved"],
] as const;
const withAccepted = (receipts: ReceiptSummary[]): ReceiptSummary[] => [...receipts, { ...receipts[0], id: "accepted-receipt", title: "Recibo aceptado", merchant: "Recibo aceptado", status: "confirmed", bandeja: { por_revisar: false, leyendo: false, con_problema: false }, bandeja_group: { group: null, reason: null, label: "accepted", draft_id: null, version: null } }];
const heading = (page: Awaited<ReturnType<typeof mount>>, word: string) => [...page.host.querySelectorAll("#reception-list > div:first-child > span")].some(cell => cell.textContent === word);
const pill = (row: Element | undefined) => row?.querySelector<HTMLElement>('[data-testid="status-pill"]') ?? null;
/** What a row's Estado cell says, all of it: the pill and anything beside it. */
const stateCell = (row: Element) => pill(row)?.parentElement?.textContent ?? null;

test("Todos shows each of the server's five labels as a pill with its words and its tone", async () => {
  const page = await mount({ tweak: withAccepted });
  assert.equal(heading(page, "Estado"), true);
  for (const [name, label, words, tone] of LABELS) {
    const shown = pill(page.row(name));
    assert.equal(shown?.textContent, words, label);
    assert.equal(shown?.className, `workflow ${tone}`, label);
    assert.equal(shown?.getAttribute("data-label"), label);
  }
  assert.equal(new Set(LABELS.map(([, , , tone]) => tone)).size, 5, "no two labels share a tone");
});

test("the pill is the server's label and nothing the web works out from the row", async () => {
  // A row whose status and reason say one thing and whose label says another: the label wins. A row the server gave no label shows no pill.
  const page = await mount({ tweak: receipts => receipts.map(receipt => receipt.id === "problem-receipt" ? { ...receipt, bandeja_group: { ...receipt.bandeja_group!, label: "ready" as const } } : receipt.id === "review-receipt" ? { ...receipt, bandeja_group: { ...receipt.bandeja_group!, label: null } } : receipt) });
  assert.equal(pill(page.row("Recibo con problema"))?.textContent, "Listo para aceptar");
  assert.ok(page.row("Recibo admitido"));
  assert.ok(pill(page.row("Recibo admitido")) === null);
});

test("Por resolver holds the rows that could not be read or need attention, under Estado with the label alone", async () => {
  const page = await mount({ tweak: withAccepted });
  assert.equal(page.tab("attention")?.firstChild?.textContent, "Por resolver");
  await page.click(page.tab("attention"));
  assert.equal(heading(page, "Estado"), true);
  assert.equal(heading(page, "Motivo"), false);
  assert.deepEqual(rows(page).map(row => pill(row)?.getAttribute("data-label")).sort(), ["cant_read", "needs_attention", "needs_attention", "needs_attention"], "two receipts, the open note and the email that brought nothing");
  for (const row of rows(page)) assert.ok(["No se pudo leer", "Necesita atención"].includes(stateCell(row) ?? ""), `the cell says the label and no reason: ${stateCell(row)}`);
  await page.click(page.host.querySelector<HTMLButtonElement>('button[aria-label="Opciones de vista"]'));
  const columns = [...document.querySelectorAll('section[aria-label="Columnas"] li')].map(item => item.textContent);
  assert.ok(columns.some(text => text?.startsWith("Estado")), "the settings name the column as the header does");
  assert.ok(!columns.some(text => text?.startsWith("Motivo")));
});

test("Listos shows Estado like the other tabs, with the label alone on every row", async () => {
  const page = await mount();
  await page.click(page.tab("listos"));
  assert.equal(heading(page, "Estado"), true);
  assert.equal(rows(page).length, 3);
  for (const row of rows(page)) {
    assert.equal(pill(row)?.getAttribute("data-label"), "ready");
    assert.equal(stateCell(row), "Listo para aceptar");
  }
});

test("no row on any tab shows a reason", async () => {
  const page = await mount({ tweak: withAccepted });
  const labels = new Set<string>(LABELS.map(([, , text]) => text));
  const reasons = ["Falta el NCF", "Guardado, sin leer", "Nota escrita", "Este tipo de archivo no se puede guardar como documento"];
  for (const name of ["Recibo admitido", "Nota admitida", "Boletín semanal"]) assert.ok(page.row(name), name);
  for (const view of ["all", "attention", "listos"] as const) {
    await page.click(page.tab(view));
    assert.ok(rows(page).length > 0);
    assert.ok(page.host.querySelector('[data-testid="reception-reason"]') === null);
    for (const row of rows(page)) {
      const cell = stateCell(row);
      if (cell !== null) assert.ok(labels.has(cell), `${view}: ${cell}`);
      for (const reason of reasons) assert.ok(!row.textContent?.includes(reason), `${view}: ${reason}`);
    }
  }
});

test("the file button names the file in one tooltip and keeps its label", async () => {
  const page = await mount();
  const { TOOLTIP_DELAY_MS } = await import("@/components/ui/Tooltip");
  const file = page.row("Recibo con problema")!.querySelector<HTMLButtonElement>('[data-testid="reception-original"]')!;
  const name = (page.context.records.inbox.find(receipt => receipt.id === "problem-receipt")!.filename)!;
  assert.ok(name);
  assert.equal(file.hasAttribute("title"), false, "a native title would show a second tooltip");
  assert.equal(file.getAttribute("aria-label"), `Abrir original: ${name}`);
  await page.act(async () => { file.dispatchEvent(new MouseEvent("mouseover", { bubbles: true })); });
  await page.act(async () => { await new Promise(resolve => setTimeout(resolve, TOOLTIP_DELAY_MS + 30)); });
  assert.equal(document.querySelectorAll('[role="tooltip"]').length, 1);
  assert.equal(document.querySelector('[role="tooltip"]')?.textContent, name);
});

test("Listos keeps the owner selection; Por resolver reserves blank slots for ineligible rows", async () => {
  const page = await mount();
  const boxes = () => page.host.querySelectorAll("#reception-list input[type=checkbox]").length;
  const slots = () => page.host.querySelectorAll('[class~="checkbox"]').length;
  assert.equal(page.host.querySelector('[data-testid="reception-preview"]')?.getAttribute("data-selectable"), "false");
  assert.equal(boxes(), 0);
  assert.equal(slots(), 0, "no empty box column either");
  await page.click(page.tab("attention"));
  assert.equal(boxes(), 0);
  assert.equal(slots() > 0, true, "the rows without server join flags have empty slots");
  await page.click(page.tab("listos"));
  assert.equal(boxes(), 4, "three rows and the page box");
});

test("the row returns to the tab it was opened from", async () => {
  const page = await mount();
  await page.click(page.tab("listos"));
  await page.click(box(page, "Listo uno"));
  await page.click([...page.row("Listo dos")!.querySelectorAll<HTMLElement>("button")].at(-1));
  assert.equal(page.opened.at(-1)?.kind, "receipt");
  await page.remount();
  assert.equal(page.tab("listos")?.getAttribute("aria-selected"), "true");
  assert.equal(box(page, "Listo uno")?.checked, true);
});

test("a WhatsApp receipt shows the sender the server sent, or none, never one inferred from its merchant", async () => {
  const sender = async (sent_by: ReceiptSummary["sent_by"]) => {
    const page = await mount({ tweak: receipts => receipts.map(receipt => receipt.id === "review-receipt" ? { ...receipt, channel: "whatsapp" as const, email_delivery_ids: [], sent_by } : receipt) });
    await settings(page);
    await toggleSender(page);
    const cell = rows(page).find(item => item.textContent?.includes("Recibo admitido"))!.querySelector('[data-testid="reception-sender"]');
    const shown = [cell?.getAttribute("data-known"), cell?.textContent];
    await cleanup(); cleanup = async () => {}; window.localStorage.clear(); document.body.innerHTML = "";
    return shown;
  };
  assert.deepEqual(await sender({ id: "whatsapp:link", kind: "whatsapp", phone_last4: "4821" }), ["true", "···4821"]);
  assert.deepEqual(await sender(null), ["false", "Sin dato"]);
});

test("with Canal, Adjunto and Enviado por apart, a row's cells and focus stops come in the order its columns show", async () => {
  window.localStorage.setItem("cuadrao:bandeja_columns:v1", JSON.stringify({ order: ["source", "file", "sender", "status", "arrival", "amount", "currency"], hidden: ["amount", "currency"], density: "amplio" }));
  const own = ["scrollWidth", "clientWidth"].map(key => [key, Object.getOwnPropertyDescriptor(HTMLElement.prototype, key)] as const);
  Object.defineProperty(HTMLElement.prototype, "scrollWidth", { configurable: true, get: () => 200 });
  Object.defineProperty(HTMLElement.prototype, "clientWidth", { configurable: true, get: () => 100 });
  try {
    const page = await mount({ tweak: receipts => receipts.map(receipt => receipt.id === "review-receipt" ? { ...receipt, channel: "email" as const, email_delivery_ids: ["email-estacion"] } : receipt) });
    const row = page.row("Recibo admitido")!;
    const place = (node: Element) => Number((node.closest<HTMLElement>('[style*="--col"]')?.style.getPropertyValue("--col")) || 0);
    const inOrder = (places: number[]) => places.every((value, index) => index === 0 || places[index - 1] <= value);
    const cells = [...row.querySelectorAll<HTMLElement>('[style*="--col"]')].map(place);
    assert.ok(inOrder(cells), `cells by place: ${cells.join(",")}`);
    assert.equal(row.querySelector('[data-testid="reception-sender"]')?.getAttribute("tabindex"), "0", "a cut-off sender takes focus");
    assert.ok(row.querySelector('[data-testid="reception-original"]'), "Adjunto holds a focusable file button");
    const stops = [...row.querySelectorAll('button, input, a[href], [tabindex]:not([tabindex="-1"])')].map(place);
    assert.ok(inOrder(stops), `focus stops by place: ${stops.join(",")}`);
  } finally {
    for (const [key, descriptor] of own) {
      if (descriptor) Object.defineProperty(HTMLElement.prototype, key, descriptor);
      else delete (HTMLElement.prototype as unknown as Record<string, unknown>)[key];
    }
  }
});

const box = (page: Awaited<ReturnType<typeof mount>>, name: string) => page.row(name)?.querySelector<HTMLInputElement>('input[type="checkbox"]') ?? null;
const header = (page: Awaited<ReturnType<typeof mount>>) => page.host.querySelector<HTMLInputElement>('input[aria-label="Seleccionar esta página"]');
const approveSelected = (page: Awaited<ReturnType<typeof mount>>) => page.host.querySelector<HTMLButtonElement>('[data-testid="reception-approve-selected"]');
const confirmButton = () => document.querySelector<HTMLButtonElement>('[role="alertdialog"] button:last-of-type');
const answering = (outcome: (item: ListoItem) => Partial<ListoApproval> = () => ({ outcome: "applied" })) => {
  const calls: { items: ListoItem[]; key: string }[] = [];
  const approveListos: BusinessDataSource["approveListos"] = async (items, key) => { calls.push({ items: [...items], key }); return { results: items.map(item => ({ draft_id: item.draft_id, outcome: "applied" as const, ...outcome(item) })) }; };
  return { calls, approveListos };
};

test("the page box takes the Listos rows", async () => {
  const page = await mount();
  await page.click(page.tab("listos"));
  assert.ok(box(page, "Listo uno"));
  await page.click(header(page));
  assert.deepEqual(["uno", "dos", "tres"].map(name => box(page, `Listo ${name}`)?.checked), [true, true, true]);
  assert.equal(page.host.querySelector('[role="region"]')?.textContent?.includes("3 seleccionados"), true);
  await page.click(header(page));
  assert.ok(approveSelected(page) === null, "taking the page box off clears the page");
});

for (const [who, options] of [["an accountant", { role: "accountant" as const }], ["a viewer", { prepare: false }]] as const) test(`${who} sees no selection and no Aceptar todos, on the server's word`, async () => {
  const page = await mount(options);
  assert.ok(page.host.querySelector('input[type="checkbox"]') === null);
  await page.click(page.tab("listos"));
  assert.ok(page.host.querySelector('input[type="checkbox"]') === null);
  assert.ok(page.host.querySelector('[data-testid="reception-approve-all"]') === null);
  assert.ok(page.row("Listo uno"), "the row itself still shows");
});

test("nothing is approved until the owner confirms the count", async () => {
  const { calls, approveListos } = answering();
  const page = await mount({ approveListos });
  await page.click(page.tab("listos"));
  await page.click(box(page, "Listo uno"));
  await page.click(box(page, "Listo tres"));
  await page.click(approveSelected(page));
  assert.equal(calls.length, 0);
  assert.match(document.querySelector('[role="alertdialog"]')?.textContent ?? "", /¿Aceptar 2 documentos\?/);
  await page.click([...document.querySelectorAll<HTMLButtonElement>('[role="alertdialog"] button')].find(button => button.textContent === "Cancelar"));
  assert.equal(calls.length, 0);
  assert.equal(box(page, "Listo uno")?.checked, true, "cancelling keeps the selection");
  await page.click(approveSelected(page));
  await page.click(confirmButton());
  await page.settle(() => calls.length === 1 && page.listsChanged() > 0);
  assert.deepEqual(calls[0].items, [{ draft_id: "draft-tres", version: 3 }, { draft_id: "draft-uno", version: 1 }]);
  assert.ok(calls[0].key);
  assert.ok(page.host.querySelector('[data-testid="reception-approval-failure"]') === null);
});

test("a second press of the confirm sends nothing more", async () => {
  const { calls, approveListos } = answering();
  const page = await mount({ approveListos });
  await page.click(page.tab("listos"));
  await page.click(box(page, "Listo uno"));
  await page.click(approveSelected(page));
  const button = confirmButton()!;
  await page.act(async () => { button.click(); button.click(); });
  await page.settle(() => page.listsChanged() > 0);
  assert.equal(calls.length, 1);
});

test("Aceptar todos sits on Listos and takes every Listos row in view, past the page", async () => {
  const { calls, approveListos } = answering();
  const page = await mount({ approveListos });
  assert.ok(page.host.querySelector('[data-testid="reception-approve-all"]') === null, "not on Todos");
  await page.click(page.tab("listos"));
  await page.click(page.host.querySelector<HTMLButtonElement>('[data-testid="reception-approve-all"]'));
  assert.match(document.querySelector('[role="alertdialog"]')?.textContent ?? "", /¿Aceptar 3 documentos\?/);
  await page.click(confirmButton());
  await page.settle(() => calls.length === 1);
  assert.deepEqual(calls[0].items.map(item => item.draft_id).sort(), ["draft-dos", "draft-tres", "draft-uno"]);
});

test("a new receipt or a poll leaves the selection alone, and a row that stops being Listos cannot be sent", async () => {
  const { calls, approveListos } = answering();
  const page = await mount({ approveListos });
  await page.click(page.tab("listos"));
  await page.click(box(page, "Listo uno"));
  await page.click(box(page, "Listo dos"));
  await page.changeArrivals();
  assert.equal(box(page, "Listo uno")?.checked, true);
  assert.equal(box(page, "Listo dos")?.checked, true, "the row that came in on its own leaves both checked");
  assert.equal([...page.host.querySelectorAll("button")].some(button => button.textContent === "Actualizar lista"), false);
  await page.demote("listo-dos");
  await page.settle(() => !page.row("Listo dos"));
  assert.match(page.host.querySelector('[role="region"]')?.textContent ?? "", /1 seleccionado/);
  await page.click(approveSelected(page));
  await page.click(confirmButton());
  await page.settle(() => calls.length === 1);
  assert.deepEqual(calls[0].items.map(item => item.draft_id), ["draft-uno"]);
});

test("a partial failure says which, and those stay selected in Listos; only the unsettled one is replayed, under its own key", async () => {
  const { calls, approveListos } = answering(item => item.draft_id === "draft-dos" ? { outcome: "refused", code: "duplicate_comprobante" } : item.draft_id === "draft-tres" ? (calls.length > 1 ? { outcome: "applied" } : { outcome: "outcome_unknown", code: "business_recording_unsettled" }) : { outcome: "applied" });
  const page = await mount({ approveListos });
  await page.click(page.tab("listos"));
  await page.click(page.host.querySelector<HTMLButtonElement>('[data-testid="reception-approve-all"]'));
  await page.click(confirmButton());
  const failure = () => page.host.querySelector<HTMLElement>('[data-testid="reception-approval-failure"]');
  await page.settle(() => failure() !== null);
  assert.equal(failure()?.getAttribute("role"), "alert");
  assert.match(failure()?.textContent ?? "", /No se aceptaron 2 de 3/);
  const failedRows = [...page.host.querySelectorAll('[data-testid="reception-approval-failed-row"]')].map(row => row.textContent);
  assert.deepEqual(failedRows, ["Listo dosEste comprobante ya está registrado", "Listo tresNo sabemos si se aceptó. Reintenta para confirmarlo."]);
  assert.equal(box(page, "Listo uno")?.checked, false);
  assert.deepEqual([box(page, "Listo dos")?.checked, box(page, "Listo tres")?.checked], [true, true]);
  await page.click([...failure()!.querySelectorAll<HTMLButtonElement>("button")].find(button => button.textContent === "Reintentar"));
  await page.settle(() => calls.length === 2);
  assert.deepEqual(calls[1], { items: [{ draft_id: "draft-tres", version: 3 }], key: calls[0].key });
  await page.settle(() => /No se aceptó 1 de 3/.test(failure()?.textContent ?? ""));
  assert.equal([...failure()!.querySelectorAll("button")].some(button => button.textContent === "Reintentar"), false, "a refusal is not retried");
});

test("a request that fails shows what was refused, its Ref. and a way out", async () => {
  const approveListos: BusinessDataSource["approveListos"] = async () => { throw Object.assign(new Error("server"), { status: 500, code: "internal_error", requestId: "request-7f3a9c21" }); };
  const page = await mount({ approveListos });
  await page.click(page.tab("listos"));
  await page.click(box(page, "Listo uno"));
  await page.click(approveSelected(page));
  await page.click(confirmButton());
  const failure = () => page.host.querySelector<HTMLElement>('[data-testid="reception-approval-failure"]');
  await page.settle(() => failure() !== null);
  assert.match(failure()?.textContent ?? "", /Listo uno/);
  assert.match(failure()?.textContent ?? "", /Ref\./);
  assert.ok([...failure()!.querySelectorAll("button")].some(button => button.textContent === "Reintentar"));
  assert.equal(box(page, "Listo uno")?.checked, true);
});

test("the keyboard reaches the tabs by arrow and a Listos box by Tab order", async () => {
  const page = await mount();
  const tabs = page.host.querySelector<HTMLElement>('[role="tablist"]')!;
  page.tab("all")?.focus();
  await page.act(async () => { tabs.dispatchEvent(new KeyboardEvent("keydown", { key: "End", bubbles: true })); });
  assert.equal(page.tab("eliminados")?.getAttribute("aria-selected"), "true");
  assert.ok(document.activeElement === page.tab("eliminados"));
  await page.act(async () => { tabs.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true })); });
  assert.ok(document.activeElement === page.tab("listos"));
  assert.ok(box(page, "Listo uno")?.tabIndex !== -1);
});

const headings = (page: Awaited<ReturnType<typeof mount>>) => [...page.host.querySelectorAll<HTMLElement>("#reception-list [data-column]")].sort((a, b) => Number(a.style.getPropertyValue("--col")) - Number(b.style.getPropertyValue("--col"))).map(cell => cell.dataset.column);
const setting = (key: string) => document.querySelector<HTMLElement>(`[data-column-setting="${key}"]`);
const columnBox = (key: string) => setting(key)?.querySelector<HTMLInputElement>('input[type="checkbox"]');

const cells = (page: Awaited<ReturnType<typeof mount>>) => [...page.row("Recibo admitido")!.children].map(cell => cell.className);
const DEFAULT_HEADINGS = ["document", "file", "source", "status", "arrival"];

test("Bandeja renders Moneda at 80px in every table layout and review tab", async () => {
  window.localStorage.setItem("cuadrao:bandeja_columns:v1", JSON.stringify({ order: ["currency", "file", "source", "sender", "amount", "status", "arrival"], hidden: ["sender", "amount"], density: "amplio" }));
  const page = await mount();
  for (const tab of ["all", "attention", "listos"]) {
    await page.click(page.tab(tab));
    const preview = page.host.querySelector<HTMLElement>('[data-testid="reception-preview"]')!;
    assert.equal(headings(page)[1], "currency");
    for (const variable of ["--columns", "--laptop-columns", "--compact-columns"]) {
      const tracks = preview.style.getPropertyValue(variable).match(/minmax\([^)]*\)|\S+/g)!;
      assert.equal(tracks[tab === "all" ? 1 : 2], "80px");
    }
  }
});

test("Bandeja's column menu is the Registros menu: Contenido and the action hold their places and are no rows, every other column is a box", async () => {
  const page = await mount();
  await settings(page);
  const keys = [...document.querySelectorAll<HTMLElement>("[data-column-setting]")].map(row => row.dataset.columnSetting);
  assert.deepEqual(keys, ["file", "source", "sender", "amount", "currency", "status", "arrival"]);
  for (const key of keys) {
    assert.ok(columnBox(key!), `${key} is a box`);
    assert.equal(columnBox(key!)?.disabled, false, `${key} can hide`);
    assert.equal(setting(key!)?.querySelectorAll("button").length, 3, `${key} moves up, down and by its handle`);
  }
  assert.ok(document.querySelector('[role="dialog"] svg.lucide-lock-keyhole') === null);
  for (const fixed of ["Contenido", "Siguiente acción"]) assert.equal(document.querySelector('[role="dialog"]')?.textContent?.includes(fixed), false, `${fixed} is not in the menu`);
  assert.deepEqual(headings(page), DEFAULT_HEADINGS);
  assert.match(cells(page)[0], /identity/, "Contenido is the row's first cell");
});

test("Bandeja refuses to hide the last menu column a tab shows, and Contenido stays drawn", async () => {
  const page = await mount();
  await settings(page);
  for (const key of ["file", "source"]) await page.click(columnBox(key));
  assert.deepEqual(headings(page), ["document", "status", "arrival"]);
  assert.equal(columnBox("arrival")?.disabled, false, "Estado stays on every tab");
  await page.click(columnBox("arrival"));
  assert.deepEqual(headings(page), ["document", "status"]);
  assert.equal(columnBox("status")?.disabled, true, "no tab would keep a menu column");
  await page.click(columnBox("status"));
  assert.deepEqual(headings(page), ["document", "status"]);
  assert.match(cells(page)[0], /identity/);
});

const REVIEW_TABS = ["all", "attention", "listos"] as const;
/** The columns the settings show as on, opening them when they are closed. */
async function columnsOn(page: Awaited<ReturnType<typeof mount>>) {
  if (!setting("status")) await settings(page);
  return [...document.querySelectorAll<HTMLElement>("[data-column-setting]")].filter(row => row.querySelector<HTMLInputElement>('input[type="checkbox"]')?.checked).map(row => row.dataset.columnSetting);
}

test("on Todos, Por resolver and Listos the columns drawn are the columns the settings show as on, and hiding Estado hides it on all three", async () => {
  const page = await mount();
  const preview = () => page.host.querySelector<HTMLElement>('[data-testid="reception-preview"]')!;
  for (const status of [true, false, true]) {
    for (const tab of REVIEW_TABS) {
      await page.click(page.tab(tab));
      const on = await columnsOn(page);
      assert.equal(on.includes("status"), status, `${tab}: the settings say Estado is ${status ? "on" : "off"}`);
      assert.deepEqual(headings(page), ["document", ...on], `${tab}: the headings are the settings`);
      assert.equal(rows(page).every(row => (pill(row) !== null) === status), true, `${tab}: every row ${status ? "shows" : "hides"} its pill`);
      assert.equal(preview().dataset.status, String(status), `${tab}: the phone card lays out ${status ? "with" : "without"} Estado`);
    }
    await page.click(columnBox("status"));
  }
});

test("Bandeja keeps a reorder and a hidden column across a remount, with Contenido first and the cells in the same order as the titles", async () => {
  const page = await mount();
  await settings(page);
  const up = () => setting("arrival")!.querySelector<HTMLButtonElement>("button");
  while (!up()!.disabled) await page.click(up());
  await page.click(columnBox("file"));
  const expected = ["document", "arrival", "source", "status"];
  assert.deepEqual(headings(page), expected);
  assert.match(cells(page)[0], /identity/, "Contenido stays first");
  assert.match(cells(page)[1], /arrival/);
  assert.match(cells(page).at(-1)!, /rowActions/, "the actions stay last");
  await page.remount();
  assert.deepEqual(headings(page), expected);
  await settings(page);
  await page.click([...document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button')].find(button => button.textContent === "Restaurar valores iniciales"));
  assert.deepEqual(headings(page), DEFAULT_HEADINGS);
});

test("a layout kept before Contenido held its place loads with Contenido first and shown", async () => {
  window.localStorage.setItem("cuadrao:bandeja_columns:v1", JSON.stringify({ order: ["arrival", "status", "document", "file", "source", "sender", "amount", "currency"], hidden: ["document", "sender", "amount", "currency"], density: "amplio" }));
  const page = await mount();
  assert.deepEqual(headings(page), ["document", "arrival", "status", "file", "source"], "the other choices are kept");
  assert.match(cells(page)[0], /identity/);
  assert.ok(page.row("Recibo admitido")?.textContent?.includes("Recibo admitido"));
});

test("Bandeja keeps a hidden column, a reorder and the row height on screen when the device refuses to read or keep them", async () => {
  const { getItem, setItem } = Storage.prototype;
  const refuse = () => { throw new DOMException("blocked", "SecurityError"); };
  Storage.prototype.getItem = refuse;
  Storage.prototype.setItem = refuse;
  try {
    const page = await mount();
    await settings(page);
    await page.click(columnBox("file"));
    assert.deepEqual(headings(page), ["document", "source", "status", "arrival"], "the hidden column leaves");
    await page.click(setting("arrival")!.querySelector<HTMLButtonElement>("button"));
    assert.deepEqual(headings(page), ["document", "source", "arrival", "status"], "the moved column moves");
    await page.click([...document.querySelectorAll<HTMLElement>('[role="dialog"] button')].find(button => button.textContent === "Altura de filas"));
    const height = (name: string) => [...document.querySelectorAll("label")].find(label => label.textContent === name)!.querySelector("input")!;
    await page.click(height("Compacto"));
    assert.equal(height("Compacto").checked, true, "the chosen row height holds");
  } finally {
    Storage.prototype.getItem = getItem;
    Storage.prototype.setItem = setItem;
  }
});

test("on a phone the original covers the page: a tap on its header opens nothing behind it, and its X closes it", async () => {
  const page = await mount({ width: 390 });
  const file = page.row("Recibo con problema")!.querySelector<HTMLButtonElement>('[data-testid="reception-original"]')!;
  await page.act(async () => file.click());
  const sheet = () => document.querySelector<HTMLElement>('[role="dialog"]');
  assert.ok(sheet(), "the original opens as a sheet");
  await page.act(async () => sheet()!.querySelector("h2")!.click());
  assert.deepEqual(page.opened, [], "the row under the sheet did not open");
  assert.ok(sheet(), "the sheet stays open");
  await page.act(async () => sheet()!.querySelector<HTMLButtonElement>('button[aria-label="Cerrar"]')!.click());
  assert.ok(sheet() === null);
  assert.deepEqual(page.opened, [], "closing opens nothing either");
});

const DELETION = { actor: { actor_id: "c93a5c81-2f69-4c0d-932e-1a7c5526c941", display_name: "María Pérez", shown_as: "name" as const }, at: "2026-11-12T10:00:00Z", purge_at: "2026-11-19T10:00:00Z", key: "earlier-delete", previous_state: { state: "open", group: "attention" as const } };
const withDeleted = (receipts: ReceiptSummary[]): ReceiptSummary[] => [...receipts, { ...receipts[0], id: "deleted-receipt", title: "Recibo eliminado", merchant: "Recibo eliminado", status: "dismissed", deleted: DELETION, restore_available: true, bandeja: { por_revisar: false, leyendo: false, con_problema: false }, bandeja_group: { group: "eliminados", reason: null, draft_id: null, version: null } }];
const deletedRows = (page: Awaited<ReturnType<typeof mount>>) => [...page.host.querySelectorAll<HTMLElement>('[data-testid="deleted-document-row"]')];

test("Eliminados lets a person restore each original separately after a joined document is deleted", async () => {
  const names = ["Primera factura", "Segunda factura"];
  const restored: string[] = [];
  const page = await mount({ onRestore: id => restored.push(id), tweak: items => [...items, ...names.map((name, i) => ({
    ...withDeleted(items).at(-1)!, id: `original-${i}`, title: name, merchant: name, part_count: 1 as const,
  }))] });
  await page.click(page.tab("eliminados"));
  await page.settle(() => deletedRows(page).length === 2);
  for (const i of [1, 0]) {
    const row = deletedRows(page).find(node => node.textContent?.includes(names[i]));
    const button = [...(row?.querySelectorAll("button") ?? [])].find(node => node.textContent === "Restaurar");
    assert.ok(button !== undefined && !button.disabled);
    await page.click(button);
    assert.equal(restored.at(-1), `original-${i}`);
  }
  assert.deepEqual(restored, ["original-1", "original-0"]);
});
const toolbar = (page: Awaited<ReturnType<typeof mount>>) => page.host.querySelector<HTMLElement>('[data-surface-block="toolbar"]')!;
const LIST_CONTROLS: Record<string, (page: Awaited<ReturnType<typeof mount>>) => Element | null | undefined> = {
  "the arrival date": page => toolbar(page).querySelector('[role="group"][aria-label="Fecha de llegada"]'),
  Filtros: page => [...toolbar(page).querySelectorAll("button")].find(button => button.textContent?.includes("Filtros")),
  "the filter chips": page => page.host.querySelector('[data-testid="reception-filter-chips"]'),
  "the column settings": page => toolbar(page).querySelector('[data-testid="transacciones-view-options"]'),
  "Revisar documentos": page => toolbar(page).querySelector('[data-testid="business-primary-review"]'),
};

for (const width of [1440, 390]) test(`Eliminados at ${width}px keeps search and puts its help where the filters were`, async () => {
  const page = await mount({ width, role: "accountant", tweak: withDeleted });
  const search = () => toolbar(page).querySelector('input[type="search"]');
  for (const [name, find] of Object.entries(LIST_CONTROLS)) assert.ok(find(page), `Todos shows ${name}`);
  assert.equal(!!search(), width < 768, "a phone searches from the toolbar, a wide screen from the top bar");
  await page.click(page.tab("eliminados"));
  await page.settle(() => deletedRows(page).length === 1);
  for (const [name, find] of Object.entries(LIST_CONTROLS)) assert.ok(!find(page), `Eliminados hides ${name}`);
  assert.equal(!!search(), width < 768, "search stays where it was");
  assert.equal(toolbar(page).querySelector('[data-testid="deleted-list-help"]')?.textContent, "No cuentan en ningún total. Cada documento indica cuándo se borra definitivamente.");
  assert.equal(page.host.textContent?.split("No cuentan en ningún total.").length, 2, "the help shows once");
  await page.click(page.tab("all"));
  for (const [name, find] of Object.entries(LIST_CONTROLS)) assert.ok(find(page), `back on Todos, ${name} returns`);
  assert.ok(page.host.querySelector('[data-testid="deleted-list-help"]') === null);
});

test("a filter set on Todos does not narrow Eliminados, where only search applies", async () => {
  const page = await mount({ tweak: withDeleted });
  await filterSender(page, "noticias@proveedor.example");
  assert.deepEqual(rows(page).map(row => row.textContent?.includes("Boletín semanal")), [true], "the filter narrows Todos");
  await page.click(page.tab("eliminados"));
  await page.settle(() => deletedRows(page).length === 1);
  assert.match(deletedRows(page)[0].textContent ?? "", /Recibo eliminado/);
  await page.click(page.tab("all"));
  assert.equal(rows(page).length, 1, "Todos keeps its filter");
  assert.match(page.host.querySelector('[data-testid="reception-filter-chips"]')?.textContent ?? "", /noticias@proveedor\.example/);
});

test("an empty Eliminados says it is empty even when Todos is filtered", async () => {
  const page = await mount();
  await filterSender(page, "noticias@proveedor.example");
  await page.click(page.tab("eliminados"));
  await page.settle(() => page.host.querySelector('[data-testid="reception-empty"]') !== null);
  assert.match(page.host.querySelector('[data-testid="reception-empty"]')?.textContent ?? "", /No hay documentos eliminados/);
});

test("Eliminados' loading rows span the whole list, not one of its columns", async () => {
  const page = await mount({ tweak: withDeleted });
  page.context.source.captures = () => new Promise(() => {});
  await page.click(page.tab("eliminados"));
  const pending = page.host.querySelector('#reception-list:has(> [data-testid="deleted-columns"]) > ul[data-testid="reception-pending"]');
  assert.equal(pending?.querySelectorAll(":scope > li").length, 5, "the wait keeps its five rows under the Eliminados headings");
  const css = readFileSync(join(import.meta.dir, "../components/business-app/recepcion/reception.module.css"), "utf-8");
  assert.ok(/^\.list:has\(> \.deletedColumns\) > ul > li \{ grid-column:1 \/ -1; \}$/m.test(css), "every row of the Eliminados grid, loading or loaded, takes the full line");
});


test("Bandeja uses the shared toolbar for filter controls and the Eliminados help", async () => {
  const page = await mount();
  const toolbar = () => page.host.querySelector('[data-list-filter-toolbar]');
  assert.ok(toolbar() !== null, "Bandeja uses the shared toolbar");
  assert.ok(toolbar()?.querySelector('[data-testid="reception-filter-chips"]') != null, "chips are inside the toolbar");
  await page.click(page.tab("eliminados"));
  assert.ok(toolbar()?.querySelector('[data-testid="deleted-list-help"]') != null, "Eliminados help occupies the same toolbar");
});

test("Por resolver joins only the two checked rows the server marks joinable", async () => {
  const page = await mount({ receiptsOnly: true, tweak: receipts => receipts.map((item) => item.id.startsWith("listo-")
    ? { ...item, join_available: true, bandeja_group: { group: "attention", label: "needs_attention", reason: "missing_ncf", draft_id: item.bandeja_group!.draft_id, version: 1 } }
    : item) });
  const boxes = () => [...page.host.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')];
  const join = () => page.host.querySelector<HTMLButtonElement>('[data-testid="reception-join-selected"]');
  assert.equal(boxes().length, 0);
  await page.click(page.tab("attention"));
  assert.equal(boxes().length, 3);
  assert.equal(boxes().some(box => box.getAttribute("aria-label")?.includes("página")), false);
  await page.click(boxes()[0]);
  assert.equal(join()?.textContent ?? null, null);
  await page.click(boxes()[1]);
  assert.equal(join()?.textContent, "Unir");
  assert.equal(join()?.disabled, false);
  assert.equal(boxes()[2].disabled, true);
  await page.click(boxes()[0]);
  assert.equal(boxes()[2].disabled, false);
  assert.equal(join()?.textContent ?? null, null);
});

test("a joined row names its stack and a refused join shows the existing page-limit words", async () => {
  const chosen: string[][] = [];
  const page = await mount({ receiptsOnly: true, joinParts: async (ids) => {
    chosen.push([...ids]);
    throw Object.assign(new Error("Too many pages"), { status: 422, code: "document_page_limit" });
  }, tweak: items => items.map(item => item.id.startsWith("listo-") ? {
    ...item, join_available: item.id !== "listo-tres", part_count: item.id === "listo-tres" ? 2 : 1,
    bandeja_group: { group: "attention", label: "needs_attention", reason: "missing_ncf", draft_id: item.bandeja_group!.draft_id, version: 2 },
  } : item) });
  await page.click(page.tab("attention"));
  assert.equal(page.host.querySelector('[aria-label="Documento con 2 partes"]')?.textContent, "2");
  const boxes = [...page.host.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')];
  assert.equal(boxes.length, 2);
  for (const box of boxes) await page.click(box);
  await page.click(page.host.querySelector('[data-testid="reception-join-selected"]'));
  assert.equal(chosen.length, 1);
  assert.equal(chosen[0].length, 2);
  assert.equal(page.host.querySelector('[role="alert"]')?.textContent, "El documento tiene demasiadas páginas");
});
