import assert from "node:assert/strict";
import { afterAll, beforeAll, describe, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { ReceiptDetail, ReceiptSummary } from "@/lib/business-api";
import type { BusinessDossier, BusinessDuplicateCandidate } from "@/lib/business-dossier";

// The real workspace over a small in-memory server, in live mode so the dossier's
// annotations reach the network: Uno and Dos wait in the Bandeja. Uno offers
// every write the dossier has, and its approval waits until release().
mock.module("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ push: () => undefined, replace: () => undefined }),
  usePathname: () => "/biz",
}));

const realFetch = globalThis.fetch;
const mockAuth = process.env.NEXT_PUBLIC_MOCK_AUTH;
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 800, height: 900 });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
});
afterAll(async () => {
  globalThis.fetch = realFetch;
  if (mockAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
  else process.env.NEXT_PUBLIC_MOCK_AUTH = mockAuth;
  await GlobalRegistrator.unregister();
});

const UNO = "6a000000-0000-4000-8000-000000000001";
const DOS = "6a000000-0000-4000-8000-000000000002";
const SUPPORT = "6a000000-0000-4000-8000-0000000000f1";
const WRITES = ["reviewDraft", "reviewMontos", "reviewFiscal", "reviewPurchase", "reviewSalePayment", "setDocumentType", "settleRemainder", "deleteDocument", "restoreDocument", "markPersonal", "decideFiscalInclusion", "captureNote"] as const;

function duplicateOf(draftId: string): BusinessDuplicateCandidate {
  const side = (id: string, state: "open" | "accepted") => ({ draft_id: id, counterparty: "Uno", occurred_on: "2026-10-09", amount: "3450.00", currency: "DOP", fiscal_number: "B0100000099", file: null, received_at: "2026-10-10T14:20:00Z", approved_at: null, state });
  return { draft_id: "6a000000-0000-4000-8000-0000000000d1", version: 3, basis: "read_facts", decisions: ["different_purchase", "same_purchase"], comparison: { document: side(draftId, "open"), other: side("6a000000-0000-4000-8000-0000000000d1", "open"), differences: [], recommendation: "different_purchase" } } as unknown as BusinessDuplicateCandidate;
}

async function mount(answer: "refused" | "recorded") {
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
  const { setChosenGrant } = await import("@/lib/business-grant");
  const { clearBackgroundAccepts } = await import("@/components/business-app/dossier/background-accepts");
  setChosenGrant(null);
  clearBackgroundAccepts();
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });

  const fixture = createFixtureBusinessDataSource({ chatAvailable: true });
  const template = await fixture.receipt("rcpt-ferreteria");
  const fiscal = await fixture.dossier(dossierFixtureIds.fiscal);
  const capabilities = ["read", "prepare", "approve"] as BusinessDossier["capabilities"];
  const names = { "rcpt-uno": ["Uno", UNO], "rcpt-dos": ["Dos", DOS] } as const;
  const receipts: ReceiptDetail[] = Object.entries(names).map(([id, [merchant, draftId]]) => ({
    ...template, id, merchant, title: merchant, email_original: false, draft_id: draftId, version: 2,
    bandeja_group: { ...template.bandeja_group!, draft_id: draftId, version: 2 },
    missing_fields: [], record_context: { ...template.record_context!, capabilities },
  }));
  const dossier = (draftId: string, title: string): BusinessDossier => ({
    ...structuredClone(fiscal), draft_id: draftId, title, space_id: "fixture-space", capabilities,
    facts: { ...fiscal.facts, counterparty: { ...fiscal.facts.counterparty, state: "known", value: title } } as BusinessDossier["facts"],
  });
  // Uno offers every write: its fields, Datos fiscales, a note, a supporting file, Más and a possible duplicate.
  const uno: BusinessDossier = {
    ...dossier(UNO, "Uno"),
    current_note: "Pagado en efectivo", note_edit_available: true,
    supporting_append_available: true,
    supporting_files: [{ source_id: SUPPORT, receipt_id: "6a000000-0000-4000-8000-0000000000f2", filename: "soporte.pdf", media_type: "application/pdf", preview_media_type: "application/pdf", size_bytes: 1024, state: "linked", purge_at: null, unlink_available: true, restore_available: false }],
    delete_available: true,
    listo_gaps: ["duplicate"], confirmable: ["duplicate"],
    bandeja_group: { group: "attention", reason: "duplicate", label: "needs_attention" },
    duplicate_candidates: [duplicateOf(UNO)],
  };
  const dossiers = new Map<string, BusinessDossier>([[UNO, uno], [DOS, dossier(DOS, "Dos")]]);
  const writes: string[] = [];
  let release = () => undefined as void;
  const held = new Promise<void>((resolve) => { release = resolve; });
  // A write the server takes and answers with the record unchanged.
  const write = (name: string) => async (draftId: string) => {
    writes.push(name);
    return structuredClone(dossiers.get(draftId)!);
  };
  const source = {
    ...fixture,
    mode: "live" as const,
    ...Object.fromEntries(WRITES.map((name) => [name, write(name)])),
    emailDeliveries: async () => [],
    receipts: async () => receipts.filter((item) => item.status !== "confirmed") as ReceiptSummary[],
    receiptPage: async () => ({ items: receipts.filter((item) => item.status !== "confirmed") as ReceiptSummary[], activity: { reading_count: 0, unread_count: 0, presentation: "none" as const, pending_review_count: 2, ready_to_review_count: 2, bandeja_attention_count: 2, bandeja_listo_count: 0, confirmed_count: 0, dismissed_count: 0 } }),
    receipt: async (id: string) => structuredClone(receipts.find((item) => item.id === id)!),
    dossier: async (id: string) => structuredClone(dossiers.get(id)!),
    approveDraft: async (id: string) => {
      writes.push("approveDraft");
      await held;
      if (answer === "refused") throw Object.assign(new Error("unresolved_facts"), { status: 409, code: "unresolved_facts" });
      const current = dossiers.get(id)!;
      const recorded: BusinessDossier = { ...current, version: current.version + 1, review_state: "accepted", listo_gaps: [], duplicate_candidates: [], bandeja_group: { group: null, reason: null, label: "accepted" }, approval_result: { status: "recorded", activity_id: `expense-${id}`, reviewed_version: current.version, approved_revision: current.version, approved_at: "2026-10-10T14:40:00Z", actor: { actor_id: "a", actor_kind: "owner", display_name: "Lucía", grant_id: "g", issuer_id: "a", issuer_display_name: "Lucía" } } as BusinessDossier["approval_result"] };
      dossiers.set(id, recorded);
      return structuredClone(recorded);
    },
  };
  // Annotations and duplicate decisions leave through the network: any request that is not a read is a write.
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const method = init?.method ?? (input instanceof Request ? input.method : "GET");
    if (method !== "GET") writes.push(`${method} ${new URL(String(input instanceof Request ? input.url : input)).pathname.replace(/^.*?\/business\//, "/business/")}`);
    return Response.json({ detail: { code: "unavailable" } }, { status: 503 });
  }) as typeof fetch;

  let api: ReturnType<typeof useBusiness> | null = null;
  function Probe() {
    api = useBusiness();
    return <div data-testid="panel"><BusinessPanel /></div>;
  }
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  await act(async () => root.render(
    <I18nextProvider i18n={i18n}>
      <BusinessConsentTestProvider accepted>
        <BusinessWorkspaceProvider source={source as never} userId="6a000000-0000-4000-8000-0000000000aa"><Probe /></BusinessWorkspaceProvider>
      </BusinessConsentTestProvider>
    </I18nextProvider>,
  ));
  const settle = async (done: () => boolean) => {
    for (let i = 0; i < 80 && !done(); i += 1) await act(async () => { await new Promise((resolve) => setTimeout(resolve, 25)); });
  };
  const flush = () => act(async () => { for (let i = 0; i < 6; i += 1) await new Promise((resolve) => setTimeout(resolve, 20)); });
  const heading = () => host.querySelector('[data-testid="panel"] h2')?.textContent ?? null;
  const button = (name: string) => [...host.querySelectorAll<HTMLButtonElement>('[data-testid="panel"] button')].find((item) => (item.getAttribute("aria-label") ?? item.textContent) === name) ?? null;
  await settle(() => api?.chosen != null);
  const open = async (receiptId: keyof typeof names) => {
    await act(async () => api!.openPanel({ kind: "receipt", receiptId, list: "inbox", reviewList: { scope: "inbox", receiptIds: Object.keys(names) } }));
    await settle(() => heading() === names[receiptId][0] && surfaces.every((surface) => surface.find(host) !== null || surface.absentWhenHeld));
  };
  const click = async (node: HTMLElement | null) => {
    assert.ok(node, "the control is on the page");
    await act(async () => node.click());
    await flush();
  };
  return { act, root, host, settle, heading, button, open, click, writes, release: async () => { await act(async () => release()); await flush(); } };
}

type Page = Awaited<ReturnType<typeof mount>>;
/**
 * Every place the dossier writes from. `find` is the control; a General or Datos fiscales value with no way to edit
 * renders as text, so that control is absent rather than disabled. `attempt` tries the write the control makes.
 */
type Surface = { name: string; find: (host: ParentNode) => HTMLElement | null; absentWhenHeld?: boolean; attempt?: (page: Page) => Promise<void> };
const control = (selector: string) => (host: ParentNode) => host.querySelector<HTMLElement>(`[data-testid="panel"] ${selector}`);
const labelled = (label: string) => (host: ParentNode) => [...host.querySelectorAll<HTMLElement>('[data-testid="panel"] button')].find((item) => (item.getAttribute("aria-label") ?? item.textContent) === label) ?? null;
const press = (find: Surface["find"]) => async (page: Page) => {
  const node = find(page.host);
  if (node) await page.click(node);
  // A delete asks first: confirming it is the write.
  const confirm = [...document.querySelectorAll<HTMLButtonElement>('[role="alertdialog"] button, [data-testid="document-delete-bar"] button')].find((item) => item.textContent === "Eliminar");
  if (confirm) await page.click(confirm);
};
const surfaces: Surface[] = [
  { name: "General: Comercio", find: control('[data-tab-panel="general"] [data-fact="counterparty"] button[data-row-value]'), absentWhenHeld: true },
  { name: "Montos: Subtotal", find: control('[data-tab-panel="general"] [data-fact="net_amount"] button[data-row-value]'), absentWhenHeld: true },
  { name: "General: a report choice", find: control('[data-tab-panel="general"] button[aria-haspopup="listbox"]') },
  { name: "Datos fiscales", find: control('[data-tab-panel="fiscal"] button[data-row-value]'), absentWhenHeld: true },
  { name: "Detalles: Editar nota", find: labelled("Editar nota") },
  { name: "Detalles: Agregar archivo", find: labelled("Agregar archivo") },
  { name: "Detalles: Quitar soporte.pdf", find: labelled("Quitar soporte.pdf"), attempt: press(labelled("Quitar soporte.pdf")) },
  { name: "Más: Personal", find: control('[data-testid="receipt-mark-personal"]'), attempt: press(control('[data-testid="receipt-mark-personal"]')) },
  { name: "Más: Venta", find: control('[data-testid="receipt-mark-sale"]'), attempt: press(control('[data-testid="receipt-mark-sale"]')) },
  { name: "Más: Eliminar documento", find: control('[data-testid="delete-document-menu"]'), attempt: press(control('[data-testid="delete-document-menu"]')) },
];
const enabled = (node: HTMLElement | null) => node !== null && !(node as HTMLButtonElement).disabled && node.getAttribute("aria-disabled") !== "true";
const states = (page: Page) => Object.fromEntries(surfaces.map((surface) => [surface.name, enabled(surface.find(page.host))]));
const every = (value: boolean) => Object.fromEntries(surfaces.map((surface) => [surface.name, value]));
const compare = (page: Page) => page.host.querySelector('[data-testid="panel"] [data-testid="duplicate-compare"]');

/** Aceptar y siguiente on Uno through its Parece repetido check, then back to Uno while the approval is out. */
async function backWhilePending(page: Page) {
  await page.open("rcpt-uno");
  assert.deepEqual(states(page), every(true), "before Aceptar, every write Uno offers is open");
  await page.click(page.button("Aceptar y siguiente"));
  await page.click(page.button("Aceptar de todos modos"));
  await page.settle(() => page.heading() === "Dos");
  assert.equal(page.heading(), "Dos", "the next record opened while the approval is out");
  await page.open("rcpt-uno");
}

describe("a record whose approval Aceptar y siguiente sent is still out", () => {
  test("takes no edit anywhere, sends no write, and opens again when the server refuses it", async () => {
    const page = await mount("refused");
    try {
      await backWhilePending(page);
      assert.deepEqual(states(page), every(false), "every write Uno offers waits for the approval");
      for (const surface of surfaces) await surface.attempt?.(page);
      await page.click(page.host.querySelector<HTMLElement>('[data-testid="panel"] [data-testid="dossier-status"] [data-compare]'));
      assert.ok(compare(page) === null, "Parece repetido does not open Comparar");
      assert.deepEqual(page.writes, ["approveDraft"], "nothing but the approval was sent");

      await page.release();
      await page.settle(() => enabled(surfaces[0].find(page.host)));
      assert.deepEqual(states(page), every(true), "the server refused: Uno takes edits again");
      await press(labelled("Quitar soporte.pdf"))(page);
      await press(control('[data-testid="receipt-mark-personal"]'))(page);
      assert.deepEqual(page.writes, ["approveDraft", `DELETE /business/drafts/${UNO}/supporting-files/${SUPPORT}`, "markPersonal"], "the same controls write once the server answered");
    } finally { await page.act(async () => page.root.unmount()); }
  }, 30_000);

  test("follows the recorded dossier once the server records it", async () => {
    const page = await mount("recorded");
    try {
      await backWhilePending(page);
      assert.deepEqual(states(page), every(false));
      await page.release();
      await page.settle(() => page.button("Aceptar") === null && enabled(surfaces[0].find(page.host)));
      assert.ok(page.button("Aceptar") === null, "the recorded record has no accept button");
      // The server keeps an accepted record's facts, note, files and marks editable for an owner who may approve.
      for (const name of ["General: Comercio", "Datos fiscales", "Detalles: Editar nota", "Más: Personal"]) assert.equal(states(page)[name], true, `${name} follows the recorded dossier`);
      assert.deepEqual(page.writes, ["approveDraft"]);
    } finally { await page.act(async () => page.root.unmount()); }
  }, 30_000);
});
