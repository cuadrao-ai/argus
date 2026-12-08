import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessCapture, ReceiptActivityCounts, ReceiptDetail, ReceiptPage, ReceiptSummary } from "@/lib/business-api";
import type { BusinessDossier } from "@/lib/business-dossier";

// The real workspace on a live Business, with the Bandeja and Inicio on screen, over an in-memory server that counts
// every request by what it asks for. A saved file or a saved record asks again only for what it changed (#2633).
mock.module("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ push: () => undefined, replace: () => undefined }),
  usePathname: () => "/biz",
}));

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 1440, height: 900 });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  // The open record is on screen and the window has focus, as when a person opens it.
  Object.defineProperty(document, "hasFocus", { configurable: true, value: () => true });
  globalThis.IntersectionObserver = class {
    constructor(private callback: IntersectionObserverCallback) {}
    observe(target: Element) { queueMicrotask(() => this.callback([{ target, isIntersecting: true } as IntersectionObserverEntry], this as never)); }
    unobserve() {}
    disconnect() {}
    takeRecords() { return []; }
  } as never;
});
afterAll(async () => { await GlobalRegistrator.unregister(); });

const cleanups: (() => Promise<void>)[] = [];
afterEach(async () => {
  for (const cleanup of cleanups.splice(0)) await cleanup();
  (await import("@/components/layout/overlayStack")).resetOverlayStack();
});

/** What the server reads for the workspace around its lists; a file or a record save must not repeat these per save. */
const WORKSPACE_READS = ["spaces", "spaceDirectory", "workspace", "overview", "captures", "emailDeliveries", "emailIntake", "setup"] as const;

async function business({ note = false }: { note?: boolean } = {}) {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const spanish = (await import("@/public/locales/es-419/common.json")).default;
  const { BusinessWorkspaceProvider, useBusiness } = await import("@/components/business-app/BusinessWorkspace");
  const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const { dossierFixtureIds } = await import("@/components/business-app/dossier-fixtures");
  const BusinessPanel = (await import("@/components/business-app/BusinessPanel")).default;
  const BusinessInboxPanel = (await import("@/components/business-app/BusinessInboxPanel")).default;
  const { default: BusinessSidebarNav, BusinessSidebarFooter } = await import("@/components/business-app/BusinessSidebarNav");
  const { useChatWorkspace } = await import("@/components/chat/ChatWorkspace");
  const { setChosenGrant } = await import("@/lib/business-grant");
  setChosenGrant(null);
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });

  const fixture = createFixtureBusinessDataSource({ chatAvailable: false });
  const template = await fixture.receipt("rcpt-ferreteria");
  const ready = await fixture.dossier(dossierFixtureIds.ready);
  const capabilities: ("read" | "prepare" | "approve")[] = ["read", "prepare", "approve"];
  // Uno arrived since the person last looked; Dos and Tres were seen.
  let receipts: ReceiptDetail[] = ["Uno", "Dos", "Tres"].map((merchant) => ({
    ...template, id: `rcpt-${merchant}`, title: merchant, merchant, draft_id: `draft-${merchant}`, version: 2, missing_fields: [],
    // The row names its own draft, as the server's Bandeja group does.
    bandeja_group: { ...template.bandeja_group!, draft_id: `draft-${merchant}`, version: 2 },
    record_context: { ...template.record_context!, capabilities },
    activity: { state: "ready", unread: merchant === "Uno", completion_cursor: merchant.repeat(16) },
  }));
  const dossiers = new Map<string, BusinessDossier>(receipts.map((item) => [item.draft_id!, {
    ...structuredClone(ready), draft_id: item.draft_id!, capabilities: capabilities as BusinessDossier["capabilities"],
    facts: { ...ready.facts, counterparty: { ...ready.facts.counterparty, state: "known", value: item.merchant! } } as BusinessDossier["facts"],
  }]));
  // A typed note waiting on its own draft, read through the notes list, not the receipts.
  let notes: BusinessCapture[] = note ? [{ draft_id: "draft-Nota", version: 1, revision: 1, source_id: "src-Nota", text: "Pagué 300 por transporte", received_at: "2026-10-10T12:00:00Z", review_state: "open" }] : [];
  if (note) dossiers.set("draft-Nota", { ...structuredClone(ready), draft_id: "draft-Nota", capabilities: capabilities as BusinessDossier["capabilities"] });
  let writes = 0;
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const pending = () => receipts.filter((item) => item.status !== "confirmed");
  const activity = (): ReceiptActivityCounts => {
    const waiting = pending().length + notes.filter((item) => item.review_state === "open").length;
    return { reading_count: 0, unread_count: 0, presentation: "none", pending_review_count: waiting, ready_to_review_count: waiting, bandeja_attention_count: waiting, bandeja_listo_count: 0, confirmed_count: receipts.length - waiting, dismissed_count: 0 };
  };
  const version = () => `"v${writes}"`;
  const page = (): ReceiptPage => ({ items: pending() as ReceiptSummary[], activity: activity(), version: version() });

  const asked = new Map<string, number>();
  const server = {
    ...fixture,
    mode: "live" as const,
    spaces: async () => [{ space_id: "s-own", name: "Ferretería Luna", grant_id: "g-own", role: "owner", business_role: "owner", permissions: ["read", "prepare", "approve", "manage"], capabilities }],
    emailDeliveries: async () => [],
    captures: async () => ({ items: structuredClone(notes) }),
    receipts: async () => pending() as ReceiptSummary[],
    receiptPage: async () => page(),
    receiptChanges: async (known: string | null) => (known === version() ? null : page()),
    receipt: async (id: string) => structuredClone(receipts.find((item) => item.id === id)!),
    dossier: async (id: string) => structuredClone(dossiers.get(id)!),
    markReceiptRead: async (id: string, cursor: string) => {
      writes += 1;
      receipts = receipts.map((item) => (item.id === id ? { ...item, activity: { state: "ready", unread: false, completion_cursor: cursor } } : item));
      return { state: "ready" as const, unread: false, completion_cursor: cursor };
    },
    uploadReceipt: async (file: File) => {
      await held;
      writes += 1;
      const saved: ReceiptDetail = { ...template, id: `rcpt-new-${writes}`, title: file.name, filename: file.name, merchant: null, draft_id: null, status: "queued" };
      receipts = [saved, ...receipts];
      return structuredClone(saved) as ReceiptSummary;
    },
    approveDraft: async (id: string) => {
      const current = dossiers.get(id)!;
      const recorded: BusinessDossier = { ...current, version: current.version + 1, review_state: "accepted", approval_result: { status: "recorded", activity_id: `expense-${id}`, reviewed_version: current.version, approved_revision: current.version, approved_at: "2026-10-10T14:40:00Z", actor: { actor_id: "a", actor_kind: "member", display_name: "Lucía", grant_id: "g-own", issuer_id: "a", issuer_display_name: "Lucía" } } };
      dossiers.set(id, recorded);
      writes += 1;
      receipts = receipts.map((item) => (item.draft_id === id ? { ...item, status: "confirmed", version: item.version + 1 } : item));
      notes = notes.map((item) => (item.draft_id === id ? { ...item, version: item.version + 1, review_state: "accepted" } : item));
      return { ...structuredClone(recorded), inbox_counts: activity() };
    },
  };
  const source = Object.fromEntries(Object.entries(server).map(([name, value]) => [name, typeof value !== "function" ? value : (...args: unknown[]) => {
    const key = name === "receiptPage" ? `receiptPage:${String(args[0])}` : name;
    asked.set(key, (asked.get(key) ?? 0) + 1);
    return (value as (...args: unknown[]) => unknown)(...args);
  }]));

  let api: ReturnType<typeof useBusiness> | null = null;
  const shell = { currentView: "workspace", conversationId: null, isBelowTablet: false, sidebarCollapsed: false, greetingName: null, showWorkspace: () => undefined, newChat: () => undefined, prepareQuestion: () => undefined, openSearch: () => undefined } as never;
  function Screen() {
    api = useBusiness();
    const chat = useChatWorkspace();
    return <>
      <header>{chat?.headerSearch?.(shell)}{chat?.headerActions?.(shell)}</header>
      <div data-testid="sidebar"><BusinessSidebarNav shell={shell} /><BusinessSidebarFooter shell={shell} /></div>
      <div data-testid="bandeja"><BusinessInboxPanel /></div>
      <div data-testid="panel"><BusinessPanel /></div>
    </>;
  }
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  await act(async () => root.render(
    <I18nextProvider i18n={i18n}>
      <BusinessConsentTestProvider accepted>
        <BusinessWorkspaceProvider source={source as never}><Screen /></BusinessWorkspaceProvider>
      </BusinessConsentTestProvider>
    </I18nextProvider>,
  ));
  cleanups.push(async () => { await act(async () => root.unmount()); host.remove(); });
  const turn = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 10)); });
  const until = async (done: () => boolean, what: string) => { for (let i = 0; i < 300 && !done(); i += 1) await turn(); assert.ok(done(), what); };
  /** Waits until nothing new has been asked for a while, so every follow-up read of the last save is counted. */
  const quiet = async () => {
    let seen = -1;
    for (let i = 0; i < 100; i += 1) {
      const total = [...asked.values()].reduce((sum, value) => sum + value, 0);
      if (total === seen) return;
      seen = total;
      await act(async () => { await new Promise((resolve) => setTimeout(resolve, 150)); });
    }
  };
  const click = (node: HTMLElement | null | undefined) => { assert.ok(node, "the control is on the page"); return act(async () => node.click()); };
  const attentionTab = () => host.querySelector('[data-testid="bandeja"] [data-testid="reception-count-attention"]')?.textContent ?? null;
  const sidebarBadge = () => host.querySelector('[data-testid="business-inbox-count"]')?.textContent ?? null;
  const bandejaRows = () => host.querySelectorAll('[data-testid="bandeja"] [data-testid="reception-row"]').length;
  const waiting = String(3 + notes.length);
  await until(() => sidebarBadge() === waiting && attentionTab() === waiting && bandejaRows() === 3 + notes.length, "the Bandeja shows every waiting receipt and note");
  await quiet();
  return {
    act, api: () => api!, until, quiet, click, attentionTab, sidebarBadge, bandejaRows, release: () => release(),
    island: () => document.querySelector<HTMLElement>('[data-testid="receipt-upload-island"]'),
    /** Requests by what they asked, since the last call. */
    take: () => { const taken = Object.fromEntries([...asked.entries()].sort()); asked.clear(); return taken; },
  };
}

const workspaceReads = (counts: Record<string, number>) => Object.fromEntries(WORKSPACE_READS.map((name) => [name, counts[name] ?? 0]));
const listReads = (counts: Record<string, number>) => (counts["receiptPage:inbox"] ?? 0) + (counts["receiptPage:all"] ?? 0) + (counts.receiptChanges ?? 0) + (counts.receipts ?? 0);

test("ten saved files ask for no workspace, overview, directory, notes or emails again, and the list once the batch is in", async () => {
  const page = await business();
  page.take();
  await page.click(document.querySelector<HTMLElement>('[data-testid="business-primary-upload"]'));
  const picker = () => [...document.querySelectorAll<HTMLElement>('[role="dialog"]')].find((node) => node.textContent?.includes("Agregar documentos"))?.querySelector<HTMLInputElement>('input[type="file"]:not([capture])') ?? null;
  await page.until(() => picker() !== null, "Agregar is open with its picker");
  await page.act(async () => {
    const transfer = new DataTransfer();
    for (let index = 1; index <= 10; index += 1) transfer.items.add(new File(["recibo"], `recibo-${index}.jpg`, { type: "image/jpeg" }));
    picker()!.files = transfer.files;
    picker()!.dispatchEvent(new Event("change", { bubbles: true }));
  });
  await page.click([...document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button')].find((button) => button.getAttribute("aria-label") === "Cerrar"));
  await page.act(async () => page.release());
  await page.until(() => page.island()?.textContent === "10 subidos", "the island counts the ten saved files");
  await page.until(() => page.bandejaRows() === 13, "the Bandeja shows every saved file");
  await page.quiet();
  const counts = page.take();
  assert.equal(counts.uploadReceipt, 10, "every file was sent once");
  // Agregar reads the forwarding address once as it opens; the setup steps are read once the batch is in.
  assert.deepEqual(workspaceReads(counts), { spaces: 0, spaceDirectory: 0, workspace: 0, overview: 0, captures: 0, emailDeliveries: 0, emailIntake: 1, setup: 1 }, `only setup asks again, once the batch is in: ${JSON.stringify(counts)}`);
  assert.ok(listReads(counts) <= 3, `the lists are read once the batch is in, not per file: ${JSON.stringify(counts)}`);
  assert.equal(page.sidebarBadge(), "13", "the badge counts every saved file");
  assert.equal(page.attentionTab(), "13", "the Bandeja tab counts every saved file");
});

test("accepting a record asks again for its list and notes only, and every count still moves", async () => {
  const page = await business();
  await page.act(async () => page.api().openPanel({ kind: "receipt", receiptId: "rcpt-Uno", list: "inbox", reviewList: { scope: "inbox", receiptIds: ["rcpt-Uno", "rcpt-Dos", "rcpt-Tres"] } }));
  const accept = () => [...document.querySelectorAll<HTMLButtonElement>("button")].find((item) => item.textContent === "Aceptar") ?? null;
  await page.until(() => accept() !== null, "Aceptar is on the record");
  await page.quiet();
  page.take();
  await page.click(accept());
  const confirmation = [...document.querySelectorAll<HTMLButtonElement>('[role="alertdialog"] button')].find((item) => item.textContent === "Aceptar");
  if (confirmation) await page.click(confirmation);
  await page.until(() => page.sidebarBadge() === "2" && page.attentionTab() === "2" && page.bandejaRows() === 2, "the badge, the tab and the rows show the acceptance");
  await page.quiet();
  const counts = page.take();
  assert.equal(counts.approveDraft, 1, "the acceptance was sent once");
  // A typed note's row carries its draft's state, so an acceptance reads the notes once.
  assert.deepEqual(workspaceReads(counts), { spaces: 0, spaceDirectory: 0, workspace: 0, overview: 0, captures: 1, emailDeliveries: 0, emailIntake: 0, setup: 0 }, `only the notes ask again outside the list change check: ${JSON.stringify(counts)}`);
  assert.equal(counts["receiptPage:inbox"] ?? 0, 0, `the Bandeja list moves through its change check: ${JSON.stringify(counts)}`);
  assert.equal(counts.receiptChanges, 1, `one change check: ${JSON.stringify(counts)}`);
  assert.ok((counts.receipt ?? 0) <= 1, `the open record is read again at most once: ${JSON.stringify(counts)}`);
});

test("accepting a typed note takes its row off the Bandeja with the counts", async () => {
  const page = await business({ note: true });
  await page.act(async () => page.api().openPanel({ kind: "draft", draftId: "draft-Nota", list: "inbox" }));
  const accept = () => [...document.querySelectorAll<HTMLButtonElement>("button")].find((item) => item.textContent === "Aceptar") ?? null;
  await page.until(() => accept() !== null, "Aceptar is on the note's record");
  await page.click(accept());
  const confirmation = [...document.querySelectorAll<HTMLButtonElement>('[role="alertdialog"] button')].find((item) => item.textContent === "Aceptar");
  if (confirmation) await page.click(confirmation);
  await page.until(() => page.sidebarBadge() === "3" && page.attentionTab() === "3", "the counts show the acceptance");
  await page.until(() => page.bandejaRows() === 3, "the accepted note leaves the Bandeja");
});

test.each([
  { receipt: "rcpt-Dos", seen: true, marks: 0, checks: 0 },
  { receipt: "rcpt-Uno", seen: false, marks: 1, checks: 1 },
])("opening a record (seen before: $seen) asks for nothing about the workspace, and marks it seen only when it was not", async ({ receipt, marks, checks }) => {
  const page = await business();
  page.take();
  await page.act(async () => page.api().openPanel({ kind: "receipt", receiptId: receipt, list: "inbox", reviewList: { scope: "inbox", receiptIds: ["rcpt-Uno", "rcpt-Dos", "rcpt-Tres"] } }));
  await page.until(() => [...document.querySelectorAll<HTMLButtonElement>("button")].some((item) => item.textContent === "Aceptar"), "the record is open");
  await page.quiet();
  const counts = page.take();
  assert.equal(counts.markReceiptRead ?? 0, marks, `the record is marked seen only when it was not: ${JSON.stringify(counts)}`);
  assert.deepEqual(workspaceReads(counts), { spaces: 0, spaceDirectory: 0, workspace: 0, overview: 0, captures: 0, emailDeliveries: 0, emailIntake: 0, setup: 0 }, `opening asks for nothing about the workspace: ${JSON.stringify(counts)}`);
  assert.equal(counts["receiptPage:inbox"] ?? 0, 0, `the Bandeja list is not read again: ${JSON.stringify(counts)}`);
  assert.equal(counts.receiptChanges ?? 0, checks, `a seen mark moves the counts through one change check: ${JSON.stringify(counts)}`);
  assert.equal(page.sidebarBadge(), "3", "the waiting count stays the server's");
});
