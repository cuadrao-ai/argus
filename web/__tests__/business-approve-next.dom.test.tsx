import assert from "node:assert/strict";
import { afterAll, beforeAll, describe, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { CountedAnswer, ReceiptDetail, ReceiptSummary } from "@/lib/business-api";
import type { BusinessDossier } from "@/lib/business-dossier";
import { receptionRows, rowState } from "./support/reception";

// The real workspace provider over a small in-memory server: three receipts
// awaiting review in the Bandeja's order (Uno, Dos, Tres) with an email's own
// document between Uno and Dos, each receipt carrying a prepared record ready
// for approval. The sidebar badge and the review page render side by side.
mock.module("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ push: () => undefined, replace: () => undefined }),
  usePathname: () => "/biz",
}));

beforeAll(() => {
  // Below the desktop stop a record is the whole page; record-tray.dom.test.tsx covers the desktop tray.
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 800, height: 900 });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => {
  await GlobalRegistrator.unregister();
});

type Role = "owner" | "accountant";
type Refusal = { status: number; code: string };
type Options = {
  width?: number;
  strict?: boolean;
  role?: Role;
  refuse?: Refusal | null;
  /** A 200 whose approval did not record. */
  unrecorded?: "failed" | "outcome_unknown";
  /** Holds the approval, a Bandeja read or the next record's dossier until release(). */
  hold?: "approval" | "bandeja" | "next-dossier";
  nextUnavailable?: "dossier";
  bandejaFails?: boolean;
  bundle?: boolean;
};

async function mount({ width = 800, strict = false, role = "owner", refuse = null, unrecorded, hold, bandejaFails = false, nextUnavailable, bundle = false }: Options = {}) {
  (window as unknown as { happyDOM: { setViewport: (size: { width: number; height: number }) => void } }).happyDOM.setViewport({ width, height: 900 });
  const { act, StrictMode, Fragment } = await import("react");
  const Boundary = strict ? StrictMode : Fragment;
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const spanish = (await import("@/public/locales/es-419/common.json")).default;
  const { BusinessWorkspaceProvider, useBusiness } = await import("@/components/business-app/BusinessWorkspace");
  const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const { dossierFixtureIds } = await import("@/components/business-app/dossier-fixtures");
  const BusinessPanel = (await import("@/components/business-app/BusinessPanel")).default;
  const BusinessSidebarNav = (await import("@/components/business-app/BusinessSidebarNav")).default;
  const { setChosenGrant } = await import("@/lib/business-grant");
  const { clearBackgroundAccepts } = await import("@/components/business-app/dossier/background-accepts");
  const { clearToasts, useToasts } = await import("@/components/business-app/foundation/toasts");
  setChosenGrant(null);
  clearBackgroundAccepts();
  clearToasts();
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });

  const fixture = createFixtureBusinessDataSource();
  const template = await fixture.receipt("rcpt-ferreteria");
  const ready = await fixture.dossier(dossierFixtureIds.ready);
  const capabilities = role === "owner" ? ["read", "prepare", "approve"] : ["read", "prepare"];
  const names = { "rcpt-uno": "Uno", "rcpt-email": null, "rcpt-dos": "Dos", "rcpt-tres": "Tres" } as const;
  let receipts: ReceiptDetail[] = Object.entries(names).map(([id, merchant]) => ({
    ...template,
    id,
    merchant,
    title: merchant,
    email_original: merchant === null,
    draft_id: merchant === null ? null : `draft-${id}`,
    version: 2,
    // The row names the draft an approval takes, as the server's Bandeja group does.
    bandeja_group: merchant === null ? null : { ...template.bandeja_group!, draft_id: `draft-${id}`, version: 2 },
    missing_fields: [],
    record_context: { ...template.record_context!, capabilities },
  }));
  const dossiers = new Map<string, BusinessDossier>(
    receipts.filter((item) => item.draft_id).map((item) => [
      item.draft_id!,
      { ...structuredClone(ready), draft_id: item.draft_id!, title: item.merchant, capabilities: capabilities as BusinessDossier["capabilities"], facts: { ...ready.facts, counterparty: { ...ready.facts.counterparty, state: "known", value: item.merchant! } } as BusinessDossier["facts"] },
    ]),
  );
  const bundleId = "rcpt-dos";
  const parentDraft = "draft-rcpt-dos";
  const childIds = ["child-z", "child-a"];
  const namesInScan = ["Compra primera", "Compra segunda"];
  const draftsInScan = namesInScan.map((merchant, index) => ({
    index: index + 1, page: 1, merchant, amount: "200", currency: "DOP", occurred_on: "2026-12-14",
  }));
  if (bundle) {
    receipts = receipts.map(item => ({
      ...item, received_at: item.id === "rcpt-uno" ? "2026-12-16T11:00:00Z" : item.id === bundleId ? "2026-12-16T10:00:00Z" : "2026-12-16T09:00:00Z",
    }));
    const original = dossiers.get(parentDraft)!;
    dossiers.set(parentDraft, { ...original, origin: null, title: "Dos", document_list: { create_available: true, converted: false, documents: draftsInScan } });
  }
  const removed = new Map<string, "eliminados" | "purged">();
  const pending = () => receipts.filter((item) => item.status !== "confirmed" && !removed.has(item.draft_id ?? ""));
  const approvals: [string, number, string][] = [];
  let pageReads = 0;
  let bandejaReads = 0;
  let receiptReads = 0;
  const dossierReads: string[] = [];
  const sourceReads: string[] = [];
  let release = () => undefined as void;
  const held = new Promise<void>((resolve) => { release = resolve; });
  const counts = () => {
    const waiting = pending().filter((item) => !item.email_original).length;
    const confirmed = receipts.filter((item) => item.status === "confirmed" && !item.email_original).length;
    return { reading_count: 0, unread_count: 0, presentation: "none" as const, pending_review_count: waiting, ready_to_review_count: waiting, bandeja_attention_count: waiting, bandeja_listo_count: 0, confirmed_count: confirmed, dismissed_count: 0 };
  };
  const source = {
    ...fixture,
    // No email waits in this Bandeja, so approving the last receipt empties it.
    emailDeliveries: async () => [],
    receipts: async () => {
      bandejaReads += 1;
      if (hold === "bandeja") await held;
      if (bandejaFails) throw Object.assign(new Error("unavailable"), { status: 503 });
      return pending() as ReceiptSummary[];
    },
    receiptPage: async (view: "inbox" | "all") => {
      pageReads += 1;
      return { items: (view === "all" ? receipts.filter((item) => !removed.has(item.draft_id ?? "")) : pending()) as ReceiptSummary[], activity: counts() };
    },
    receipt: async (id: string) => {
      receiptReads += 1;
      return structuredClone(receipts.find((item) => item.id === id)!);
    },
    receiptSource: async (id: string, options?: { purpose?: string }) => {
      sourceReads.push(`${id}:${options?.purpose ?? "source"}`);
      return fixture.receiptSource(id, options as never);
    },
    dossier: async (id: string) => {
      dossierReads.push(id);
      if (id === "draft-rcpt-dos" && hold === "next-dossier") await held;
      if (id === "draft-rcpt-dos" && nextUnavailable === "dossier") throw Object.assign(new Error("unavailable"), { status: 503 });
      if (removed.get(id) === "purged") throw Object.assign(new Error("gone"), { status: 404, code: "business_record_not_found" });
      return structuredClone(dossiers.get(id)!);
    },
    createDocuments: async (id: string, _version: number, indexes: number[]) => {
      assert.equal(id, parentDraft);
      assert.deepEqual(indexes, [1, 2]);
      const parent = receipts.find(item => item.id === bundleId)!;
      const children = draftsInScan.map((entry, index) => {
        const draftId = childIds[index];
        const peer = 1 - index;
        dossiers.set(draftId, {
          ...structuredClone(ready), draft_id: draftId, title: entry.merchant,
          document_origin: {
            parent_draft_id: parentDraft, page: entry.page, index: entry.index, count: 2, area: null,
            siblings: [{ draft_id: childIds[peer], name: namesInScan[peer], page: entry.page, area: null }],
          },
        });
        return { ...parent, id: draftId, draft_id: draftId, title: entry.merchant, merchant: entry.merchant, source_receipt_id: bundleId,
          bandeja_group: { ...parent.bandeja_group!, draft_id: draftId, version: ready.version } };
      });
      receipts = receipts.flatMap(item => item.id === bundleId ? children : [item]);
      return { draft_ids: childIds };
    },
    approveDraft: async (id: string, version: number, key: string) => {
      approvals.push([id, version, key]);
      if (hold === "approval") await held;
      if (refuse) throw Object.assign(new Error(refuse.code), refuse);
      const removal = removed.get(id);
      if (removal) throw Object.assign(new Error("deleted"), removal === "purged" ? { status: 404, code: "business_record_not_found" } : { status: 409, code: "stale_version" });
      const current = dossiers.get(id)!;
      if (unrecorded) return { ...structuredClone(current), approval_result: { status: unrecorded, code: "ledger_unavailable", reviewed_version: current.version }, inbox_counts: counts() } as BusinessDossier & CountedAnswer;
      const recorded: BusinessDossier = { ...current, version: current.version + 1, review_state: "accepted", approval_result: { status: "recorded", activity_id: `expense-${id}`, reviewed_version: current.version, approved_revision: current.version, approved_at: "2026-10-10T14:40:00Z", actor: { actor_id: "a", actor_kind: "owner", display_name: "Lucía", grant_id: "g", issuer_id: "a", issuer_display_name: "Lucía" } } as BusinessDossier["approval_result"] };
      dossiers.set(id, recorded);
      receipts = receipts.map((item) => (item.draft_id === id ? { ...item, status: "confirmed", version: item.version + 1, bandeja_group: { group: null, reason: null, label: "accepted", draft_id: null, version: null } } : item));
      return { ...structuredClone(recorded), inbox_counts: counts() };
    },
  };

  let api: ReturnType<typeof useBusiness> | null = null;
  const toasts = new Map<number, string>();
  const shell = { currentView: "workspace" as const, conversationId: null, isBelowTablet: false, sidebarCollapsed: false, showWorkspace: () => undefined, newChat: () => undefined, prepareQuestion: () => undefined };
  function Probe() {
    api = useBusiness();
    for (const toast of useToasts()) toasts.set(toast.id, toast.text);
    return (
      <div>
        <div data-testid="sidebar"><BusinessSidebarNav shell={shell} /></div>
        <div data-testid="panel"><BusinessPanel /></div>
      </div>
    );
  }
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => {
    root.render(
      <Boundary><I18nextProvider i18n={i18n}>
        <BusinessConsentTestProvider accepted>
          <BusinessWorkspaceProvider source={source as never}>
            <Probe />
          </BusinessWorkspaceProvider>
        </BusinessConsentTestProvider>
      </I18nextProvider></Boundary>,
    );
  });
  const settle = async (done: () => boolean) => {
    for (let i = 0; i < 80; i += 1) {
      await act(async () => { await new Promise((resolve) => setTimeout(resolve, 25)); });
      if (done()) return;
    }
  };
  const button = (name: string) => [...host.querySelectorAll<HTMLButtonElement>('[data-testid="panel"] button')].find((item) => item.textContent === name) ?? null;
  const badge = () => host.querySelector('[data-testid="business-inbox-count"]')?.textContent ?? null;
  const heading = () => host.querySelector('[data-testid="panel"] h2')?.textContent ?? null;
  await settle(() => badge() !== null);
  /** Opens a receipt as the Bandeja does, with the list it was opened from; `receiptIds` names another list, and null opens it with none. */
  const open = async (receiptId: string, receiptIds?: readonly string[] | null) => {
    const reviewList = receiptIds === null ? undefined : receiptIds ? { scope: "batch" as const, receiptIds } : { scope: "inbox" as const, receiptIds: Object.keys(names) };
    await act(async () => api!.openPanel({ kind: "receipt", receiptId, ...(reviewList ? { list: "inbox", reviewList } : {}) }));
    await settle(() => heading() === names[receiptId as keyof typeof names] && (button("Aceptar") !== null || (host.textContent ?? "").includes("Puedes revisar")));
  };
  const click = async (name: string, done: () => boolean) => {
    const target = button(name);
    assert.ok(target, `${name} is on the page`);
    await act(async () => target.click());
    const confirmation = [...document.querySelectorAll<HTMLButtonElement>('[role="alertdialog"] button')].find((item) => item.textContent === name);
    if (confirmation) await act(async () => confirmation.click());
    await settle(done);
  };
  return {
    act, root, host, settle, open, click, button, badge, heading, approvals,
    pageReads: () => pageReads,
    bandejaReads: () => bandejaReads,
    receiptReads: () => receiptReads,
    dossierReads,
    sourceReads,
    panel: () => api!.panel,
    workspace: () => api!,
    toasts: () => [...toasts.values()],
    remove: (draftId: string, how: "eliminados" | "purged") => {
      removed.set(draftId, how);
      const current = dossiers.get(draftId)!;
      if (how === "eliminados") dossiers.set(draftId, { ...current, version: current.version + 1, deleted: { actor: { actor_id: "b", display_name: "Marta", shown_as: "name" }, at: "2026-12-05T10:00:00Z", purge_at: "2027-01-04T10:00:00Z", key: "k", previous_state: { state: "open", group: "attention" } } } as BusinessDossier);
    },
    release: async (done: () => boolean = () => false) => {
      await act(async () => release());
      await settle(done);
    },
  };
}

/** A run of receipts with no email of their own between them. */
const RUN = ["rcpt-uno", "rcpt-dos", "rcpt-tres"];

/** The record a panel shows, whatever list it was opened from. */
const opened = (panel: unknown) => { const { kind, receiptId } = panel as { kind: string; receiptId?: string }; return { kind, receiptId }; };

describe("Aceptar y siguiente on the receipt review page", () => {
  test("approval follows the origin list order and preserves it on the next receipt", async () => {
    const page = await mount({ width: 390 });
    const receiptIds = ["rcpt-uno", "rcpt-tres", "rcpt-dos"];
    try {
      await page.open("rcpt-uno", receiptIds);
      await page.click("Aceptar y siguiente", () => page.heading() === "Tres");
      assert.deepEqual(page.panel(), { kind: "receipt", receiptId: "rcpt-tres", list: "inbox", reviewList: { scope: "batch", receiptIds } });
    } finally { await page.act(async () => page.root.unmount()); }
  });

  test.each([{ receiptIds: ["rcpt-uno"] }, { receiptIds: [] as string[] }])("approval never widens an exhausted origin list %j", async ({ receiptIds }) => {
    const page = await mount({ width: 390 });
    try {
      await page.open("rcpt-uno", receiptIds);
      // The last document of a run has one verb, and it still moves on.
      assert.ok(page.button("Aceptar y siguiente") === null);
      await page.click("Aceptar", () => page.panel().kind === "inbox");
      assert.equal(page.panel().kind, "inbox");
    } finally { await page.act(async () => page.root.unmount()); }
  });

  test("a receipt opened with no list shows the one Aceptar, which accepts and stays on the record", async () => {
    const page = await mount();
    try {
      await page.open("rcpt-uno", null);
      assert.ok(page.button("Aceptar y siguiente") === null, "nothing says there is a next one");
      const accept = page.button("Aceptar");
      assert.ok(accept?.hasAttribute("data-review-primary"), "the one verb is the primary action");
      await page.click("Aceptar", () => page.approvals.length === 1 && page.button("Aceptar") === null);
      assert.deepEqual(page.panel(), { kind: "receipt", receiptId: "rcpt-uno" });
      assert.equal(page.heading(), "Uno");
    } finally { await page.act(async () => page.root.unmount()); }
  });

  test("the owner sees green Aceptar y siguiente as the primary action, with Aceptar beside it and its keys named", async () => {
    const page = await mount();
    await page.open("rcpt-uno");
    const next = page.button("Aceptar y siguiente");
    const plain = page.button("Aceptar");
    assert.ok(next, "Aceptar y siguiente is shown");
    assert.ok(plain, "Aceptar stays");
    // The approved footer design: Aceptar y siguiente is the primary, with its keyboard hint.
    assert.ok(next.className.includes("bg-[var(--cuadrao-green)]"), "Aceptar y siguiente is the green primary button");
    assert.ok(plain.className.includes("border"), "Aceptar is the secondary button");
    assert.match(next.getAttribute("data-keys") ?? "", /↵/);
    await page.act(async () => page.root.unmount());
  });

  test("approving opens the next receipt in Bandeja order, skipping the email's own document, and the count comes from the server", async () => {
    const page = await mount();
    assert.equal(page.badge(), "3");
    await page.open("rcpt-uno");
    const readsBefore = page.pageReads();
    await page.click("Aceptar y siguiente", () => page.panel().kind === "receipt" && (page.panel() as { receiptId: string }).receiptId === "rcpt-dos" && page.badge() === "2");
    assert.deepEqual(opened(page.panel()), { kind: "receipt", receiptId: "rcpt-dos" });
    assert.equal(page.badge(), "2", "the badge reads the server's pending_review_count after the approval");
    assert.ok(page.pageReads() > readsBefore, "the Bandeja page was read again from the server");
    await page.settle(() => page.button("Aceptar y siguiente") !== null);
    assert.ok(page.button("Aceptar y siguiente"), "the next receipt opens on its own review page");
    await page.act(async () => page.root.unmount());
  });

  test("the approve request is the one Aceptar sends: same record, same version, one key", async () => {
    const viaNext = await mount();
    await viaNext.open("rcpt-uno");
    await viaNext.click("Aceptar y siguiente", () => viaNext.approvals.length === 1);
    await viaNext.act(async () => viaNext.root.unmount());

    const viaPlain = await mount();
    await viaPlain.open("rcpt-uno");
    await viaPlain.click("Aceptar", () => viaPlain.approvals.length === 1);
    await viaPlain.settle(() => false);
    assert.deepEqual(opened(viaPlain.panel()), { kind: "receipt", receiptId: "rcpt-uno" }, "Aceptar stays on the record");
    await viaPlain.act(async () => viaPlain.root.unmount());

    assert.equal(viaNext.approvals.length, 1);
    const [[nextDraft, nextVersion, nextKey]] = viaNext.approvals;
    const [[plainDraft, plainVersion, plainKey]] = viaPlain.approvals;
    assert.deepEqual([nextDraft, nextVersion], ["draft-rcpt-uno", 2]);
    assert.deepEqual([plainDraft, plainVersion], ["draft-rcpt-uno", 2]);
    assert.equal(typeof nextKey, "string");
    assert.equal(typeof plainKey, "string");
  });

  test("the next receipt is the row after the approved one, not the top of the Bandeja", async () => {
    const page = await mount();
    await page.open("rcpt-dos");
    await page.click("Aceptar y siguiente", () => (page.panel() as { receiptId?: string }).receiptId === "rcpt-tres");
    assert.deepEqual(opened(page.panel()), { kind: "receipt", receiptId: "rcpt-tres" });
    await page.act(async () => page.root.unmount());
  });

  test("approving the last row returns to the Bandeja, which lists the rows skipped before it", async () => {
    const page = await mount();
    await page.open("rcpt-tres");
    await page.click("Aceptar", () => page.panel().kind === "inbox" && page.host.querySelector('[data-testid="reception-row"]') !== null);
    await page.settle(() => false);
    assert.deepEqual(page.panel(), { kind: "inbox" }, "no jump back to an earlier row");
    const stateOf = (name: string) => rowState(receptionRows(page.host).find((row) => row.textContent?.includes(name))!);
    assert.deepEqual([stateOf("Uno"), stateOf("Dos"), stateOf("Tres")], ["Necesita atención", "Necesita atención", "Aceptado"], "the skipped rows still wait; the approved one is recorded");
    await page.act(async () => page.root.unmount());
  });

  for (const strict of [false, true]) test(`after advancing, keyboard focus is on the next receipt heading (Strict Mode ${strict})`, async () => {
    const page = await mount({ strict });
    await page.open("rcpt-uno");
    await page.click("Aceptar y siguiente", () => page.heading() === "Dos" && document.activeElement?.id === "receipt-review-title");
    assert.equal(document.activeElement?.id, "receipt-review-title");
    assert.equal(document.activeElement?.textContent, "Dos");
    await page.act(async () => page.root.unmount());
  });

  for (const nextUnavailable of ["dossier"] as const) {
    test(`an unavailable next ${nextUnavailable} never hands focus to a later receipt`, async () => {
      const page = await mount({ nextUnavailable });
      await page.open("rcpt-uno");
      await page.click("Aceptar y siguiente", () => page.host.querySelector('[data-testid="panel"] [role="alert"]') !== null);
      assert.ok(page.host.querySelector('[data-testid="panel"] [role="alert"]'), "the next page failed to load");
      await page.open("rcpt-tres");
      assert.equal(page.heading(), "Tres");
      assert.notEqual(document.activeElement?.id, "receipt-review-title", "manual navigation must not consume another receipt's focus handoff");
      await page.act(async () => page.root.unmount());
    });
  }

  test("leaving the next receipt while it loads never hands focus to a later page", async () => {
    const page = await mount({ hold: "next-dossier" });
    await page.open("rcpt-uno");
    await page.click("Aceptar y siguiente", () => (page.panel() as { receiptId?: string }).receiptId === "rcpt-dos");
    assert.equal(page.heading(), null, "the intended receipt is still loading");
    await page.act(async () => page.workspace().openPanel({ kind: "transactions" }));
    await page.release();
    await page.open("rcpt-tres");
    assert.equal(page.heading(), "Tres");
    assert.notEqual(document.activeElement?.id, "receipt-review-title");
    await page.act(async () => page.root.unmount());
  });

  test("approving the last receipt waiting shows the done state, with a way back to the Bandeja", async () => {
    const page = await mount();
    await page.open("rcpt-uno");
    await page.click("Aceptar y siguiente", () => (page.panel() as { receiptId?: string }).receiptId === "rcpt-dos");
    await page.settle(() => page.button("Aceptar y siguiente") !== null);
    await page.click("Aceptar y siguiente", () => (page.panel() as { receiptId?: string }).receiptId === "rcpt-tres");
    // The last one waiting has the one verb.
    await page.settle(() => page.heading() === "Tres" && page.button("Aceptar") !== null);
    assert.ok(page.button("Aceptar y siguiente") === null);
    await page.click("Aceptar", () => page.host.querySelector('[data-testid="receipt-review-done"]') !== null);
    assert.ok(page.host.querySelector('[data-testid="receipt-review-done"]')?.textContent?.includes("No quedan documentos por revisar"));
    assert.ok(document.activeElement?.contains(page.host.querySelector('[data-testid="receipt-review-done"]')), "focus lands on the done state");
    await page.click("Volver a la Bandeja", () => page.panel().kind === "inbox" && page.host.querySelector("#reception-tab-attention")?.textContent === "Por resolver0");
    assert.deepEqual(page.panel(), { kind: "inbox" });
    assert.deepEqual(receptionRows(page.host).filter((row) => row.dataset.kind === "receipt").map(rowState), ["Aceptado", "Aceptado", "Aceptado"], "every receipt is recorded once the server confirms it");
    assert.equal(page.badge(), null, "the badge shows no number once the server counts nothing waiting");
    await page.act(async () => page.root.unmount());
  });

  /** Opens a receipt from Registros with a run to review. */
  const openFromRegistros = async (page: Awaited<ReturnType<typeof mount>>, receiptId: string) => {
    await page.act(async () => page.workspace().openPanel({ kind: "receipt", receiptId, list: "transactions", reviewList: { scope: "batch", receiptIds: RUN } }));
    await page.settle(() => page.button("Aceptar") !== null);
  };

  test("the done state's button opens the Bandeja it names, also for a record opened from Registros", async () => {
    const page = await mount();
    await openFromRegistros(page, "rcpt-uno");
    await page.click("Aceptar y siguiente", () => (page.panel() as { receiptId?: string }).receiptId === "rcpt-dos");
    await page.settle(() => page.button("Aceptar y siguiente") !== null);
    await page.click("Aceptar y siguiente", () => (page.panel() as { receiptId?: string }).receiptId === "rcpt-tres");
    await page.settle(() => page.heading() === "Tres" && page.button("Aceptar") !== null);
    assert.equal((page.panel() as { list?: string }).list, "transactions", "the run keeps the list it was opened from");
    await page.click("Aceptar", () => page.host.querySelector('[data-testid="receipt-review-done"]') !== null);
    await page.click("Volver a la Bandeja", () => page.panel().kind !== "receipt");
    assert.deepEqual(page.panel(), { kind: "inbox" });
    await page.act(async () => page.root.unmount());
  });

  test("accepting the last of a run opened from Registros returns to Registros while others still wait", async () => {
    const page = await mount();
    await openFromRegistros(page, "rcpt-tres");
    await page.click("Aceptar", () => page.panel().kind !== "receipt");
    assert.equal(page.panel().kind, "transactions");
    await page.act(async () => page.root.unmount());
  });

  /** The line a background approval leaves on the record now open, naming the one it was for. */
  const acceptFailed = (page: Awaited<ReturnType<typeof mount>>) => page.host.querySelector<HTMLElement>('[data-testid="accept-failed"]');

  test("a refused approval moves on at once, then names the record with the existing line and leads back to it", async () => {
    const page = await mount({ refuse: { status: 409, code: "unresolved_facts" }, hold: "approval" });
    await page.open("rcpt-uno");
    await page.click("Aceptar y siguiente", () => page.heading() === "Dos");
    assert.deepEqual(opened(page.panel()), { kind: "receipt", receiptId: "rcpt-dos" }, "the next record opened before the server answered");
    assert.ok(acceptFailed(page) === null, "nothing is said while the approval is out");
    await page.release();
    await page.settle(() => acceptFailed(page) !== null);
    const notice = acceptFailed(page)!;
    assert.equal(notice.querySelector("p")?.textContent, "Uno", "the line names the record it was for");
    assert.ok(notice.textContent?.includes("La aceptación no terminó. Consulta el registro actual antes de realizar otra acción."));
    assert.ok(notice.querySelector('[data-testid="error-reference"]'), "a refusal shows its reference");
    assert.equal(page.badge(), "3", "the count stays the server's");
    const back = [...notice.querySelectorAll("button")].find((button) => button.textContent === "Abrir registro");
    assert.ok(back, "the line leads back to the record");
    await page.act(async () => back.click());
    await page.settle(() => page.heading() === "Uno" && acceptFailed(page) === null);
    assert.deepEqual(opened(page.panel()), { kind: "receipt", receiptId: "rcpt-uno" });
    assert.ok(acceptFailed(page) === null, "the record's own dossier says where it stands");
    await page.act(async () => page.root.unmount());
  });

  test("an approval whose outcome is unknown says so on the next record", async () => {
    const page = await mount({ refuse: { status: 503, code: "unavailable" } });
    await page.open("rcpt-uno");
    await page.click("Aceptar y siguiente", () => acceptFailed(page) !== null);
    assert.deepEqual(opened(page.panel()), { kind: "receipt", receiptId: "rcpt-dos" });
    assert.ok(acceptFailed(page)?.textContent?.includes("Todavía no se conoce el resultado de la acción. Consulta el estado guardado antes de realizar otra acción."));
    await page.act(async () => page.root.unmount());
  });

  for (const unrecorded of ["failed", "outcome_unknown"] as const) {
    test(`a 200 whose approval is ${unrecorded} says so on the next record and reads no list to pick it`, async () => {
      const page = await mount({ unrecorded });
      await page.open("rcpt-uno");
      await page.click("Aceptar y siguiente", () => acceptFailed(page) !== null);
      assert.deepEqual(opened(page.panel()), { kind: "receipt", receiptId: "rcpt-dos" });
      assert.ok(acceptFailed(page)?.textContent?.includes(unrecorded === "failed" ? "La aceptación no terminó." : "Todavía no se conoce el resultado"));
      assert.equal(page.bandejaReads(), 0);
      await page.act(async () => page.root.unmount());
    });
  }

  test("Aceptar y siguiente reads neither the Bandeja nor the next receipt to open it", async () => {
    const page = await mount({ bandejaFails: true });
    await page.open("rcpt-uno");
    const receiptReads = page.receiptReads();
    await page.click("Aceptar y siguiente", () => page.heading() === "Dos");
    assert.deepEqual(opened(page.panel()), { kind: "receipt", receiptId: "rcpt-dos" });
    assert.equal(page.approvals.length, 1);
    assert.equal(page.bandejaReads(), 0);
    assert.equal(page.receiptReads(), receiptReads, "the list row already names the next record's draft");
    await page.act(async () => page.root.unmount());
  });

  test("a double click on Aceptar y siguiente accepts only the record the person saw, not the one that opens under it", async () => {
    const page = await mount({ hold: "approval" });
    await page.open("rcpt-uno", RUN);
    const first = page.button("Aceptar y siguiente");
    assert.ok(first, "Aceptar y siguiente is on the page");
    await page.act(async () => first.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 })));
    assert.equal(page.heading(), "Dos", "the next record opened in the frame of the first click");
    const second = page.button("Aceptar y siguiente");
    assert.ok(second, "the next record's own button is under the pointer");
    await page.act(async () => second.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 2 })));
    await page.release();
    assert.deepEqual(page.approvals.map(([draft]) => draft), ["draft-rcpt-uno"]);
    assert.equal(page.heading(), "Dos");
    await page.act(async () => page.root.unmount());
  });

  test("a record whose approval is still out cannot be accepted again from its own dossier", async () => {
    const page = await mount({ hold: "approval" });
    await page.open("rcpt-uno");
    await page.click("Aceptar y siguiente", () => page.heading() === "Dos");
    await page.open("rcpt-uno");
    assert.ok(page.button("Aceptar")?.disabled, "Aceptar waits for the approval already sent");
    assert.equal(page.approvals.length, 1);
    await page.release();
    await page.settle(() => page.button("Aceptar") === null);
    assert.ok(page.button("Aceptar") === null, "the recorded record has no accept button");
    assert.equal(page.approvals.length, 1);
    await page.act(async () => page.root.unmount());
  });

  test("opening Transacciones while the approval is pending keeps it open when it records", async () => {
    const page = await mount({ hold: "approval" });
    await page.open("rcpt-uno");
    await page.click("Aceptar y siguiente", () => page.approvals.length === 1);
    await page.act(async () => page.workspace().openPanel({ kind: "transactions" }));
    await page.release();
    assert.deepEqual(page.panel(), { kind: "transactions" });
    assert.equal(page.bandejaReads(), 0, "nothing reads the Bandeja for a page the owner left");
    await page.act(async () => page.root.unmount());
  });

  test("switching Business while the approval is pending opens no receipt when it records", async () => {
    const page = await mount({ hold: "approval" });
    await page.open("rcpt-uno");
    await page.click("Aceptar y siguiente", () => page.approvals.length === 1);
    await page.act(async () => page.workspace().chooseBusiness("fixture-grant-client"));
    await page.release();
    assert.deepEqual(page.panel(), { kind: "overview" });
    assert.equal(page.bandejaReads(), 0);
    await page.act(async () => page.root.unmount());
  });

  test("a refused approval from one Business is never said in another", async () => {
    const page = await mount({ refuse: { status: 409, code: "unresolved_facts" }, hold: "approval" });
    await page.open("rcpt-uno");
    await page.click("Aceptar y siguiente", () => page.heading() === "Dos");
    await page.act(async () => page.workspace().chooseBusiness("fixture-grant-client"));
    await page.release();
    assert.deepEqual(page.panel(), { kind: "overview" });
    assert.ok(acceptFailed(page) === null, "the other Business shows no line from this one");
    await page.act(async () => page.root.unmount());
  });

  test("a person without approval permission never sees Aceptar y siguiente", async () => {
    const page = await mount({ role: "accountant" });
    await page.open("rcpt-uno");
    await page.settle(() => (page.host.textContent ?? "").includes("Puedes revisar"));
    assert.ok(page.button("Aceptar y siguiente") === null);
    assert.ok(page.button("Aceptar") === null);
    await page.act(async () => page.root.unmount());
  });
});

describe("a record someone else deleted while it was open", () => {
  type Page = Awaited<ReturnType<typeof mount>>;
  const closedOntoList = (page: Page) => {
    assert.deepEqual(page.panel(), { kind: "inbox" }, "back on the list the record was opened from");
    assert.deepEqual(page.toasts(), ["Ese documento ya no está."]);
    assert.equal(page.badge(), "2", "the list dropped the row at once");
    assert.ok(!receptionRows(page.host).some((row) => row.textContent?.includes("Uno")), "the row is gone");
    assert.ok(document.querySelector('[role="alertdialog"]') === null, "nothing asks to discard changes");
    assert.ok(page.host.querySelector('[data-testid="accept-failed"], [data-testid="receipt-load-error"]') === null, "no failure line");
  };

  for (const how of ["eliminados", "purged"] as const) {
    test(`Aceptar closes onto its list with the gone notice (${how})`, async () => {
      const page = await mount();
      try {
        await page.open("rcpt-uno");
        page.remove("draft-rcpt-uno", how);
        await page.click("Aceptar", () => page.panel().kind === "inbox" && receptionRows(page.host).length > 0 && page.badge() === "2");
        closedOntoList(page);
      } finally { await page.act(async () => page.root.unmount()); }
    });

    test(`Aceptar y siguiente closes onto its list with the gone notice and leaves no failed-accept line (${how})`, async () => {
      const page = await mount();
      try {
        await page.open("rcpt-uno");
        page.remove("draft-rcpt-uno", how);
        await page.click("Aceptar y siguiente", () => page.panel().kind === "inbox" && receptionRows(page.host).length > 0 && page.badge() === "2");
        closedOntoList(page);
      } finally { await page.act(async () => page.root.unmount()); }
    });
  }

  test("a background 404 after returning to the list still shows the gone notice once", async () => {
    const page = await mount({ hold: "approval" });
    try {
      await page.open("rcpt-uno");
      await page.click("Aceptar y siguiente", () => page.heading() === "Dos");
      await page.act(async () => page.workspace().openPanel({ kind: "inbox" }));
      await page.settle(() => receptionRows(page.host).length > 0);
      assert.deepEqual(page.toasts(), []);
      page.remove("draft-rcpt-uno", "purged");
      const reads = page.dossierReads.length;
      await page.release();
      assert.equal(page.approvals.length, 1);
      assert.equal(page.dossierReads.length, reads, "a gone reply needs no confirmation read");
      closedOntoList(page);
    } finally { await page.act(async () => page.root.unmount()); }
  });

  test("a background 404 does not follow the person to another Business", async () => {
    const page = await mount({ hold: "approval" });
    try {
      await page.open("rcpt-uno");
      await page.click("Aceptar y siguiente", () => page.heading() === "Dos");
      await page.act(async () => page.workspace().chooseBusiness("fixture-grant-client"));
      page.remove("draft-rcpt-uno", "purged");
      await page.release();
      assert.deepEqual(page.panel(), { kind: "overview" });
      assert.deepEqual(page.toasts(), []);
    } finally { await page.act(async () => page.root.unmount()); }
  });

  const stayedWhereTheyWent = (page: Page, where: unknown) => {
    assert.deepEqual(opened(page.panel()), where, "the person stays where they went");
    assert.equal(page.badge(), "2", "the list still dropped the row");
    assert.ok(page.host.querySelector('[data-testid="accept-failed"]') === null, "no failed-accept line");
  };

  for (const how of ["eliminados", "purged"] as const) {
    test(`a deleted answer to Aceptar that lands after the person opened another record leaves them there (${how})`, async () => {
      const page = await mount({ hold: "approval" });
      try {
        await page.open("rcpt-uno");
        page.remove("draft-rcpt-uno", how);
        await page.click("Aceptar", () => page.approvals.length === 1);
        await page.open("rcpt-dos");
        assert.equal(page.badge(), "3", "nothing dropped the row yet");
        await page.release();
        await page.settle(() => page.badge() === "2");
        stayedWhereTheyWent(page, { kind: "receipt", receiptId: "rcpt-dos" });
        assert.deepEqual(page.toasts(), [], "no foreground notice about a record they left");
      } finally { await page.act(async () => page.root.unmount()); }
    });

    test(`a deleted answer to Aceptar y siguiente that lands after the person left the next record leaves them there (${how})`, async () => {
      const page = await mount({ hold: "approval" });
      try {
        await page.open("rcpt-uno");
        page.remove("draft-rcpt-uno", how);
        await page.click("Aceptar y siguiente", () => page.heading() === "Dos");
        await page.open("rcpt-tres");
        assert.equal(page.badge(), "3", "nothing dropped the row yet");
        await page.release();
        await page.settle(() => page.badge() === "2");
        stayedWhereTheyWent(page, { kind: "receipt", receiptId: "rcpt-tres" });
        assert.deepEqual(page.toasts(), ["Ese documento ya no está."], "the background notice follows them");
      } finally { await page.act(async () => page.root.unmount()); }
    });
  }

  test("a real version conflict on Aceptar keeps today's line and the record", async () => {
    const page = await mount({ refuse: { status: 409, code: "stale_version" } });
    try {
      await page.open("rcpt-uno");
      await page.click("Aceptar", () => (page.host.textContent ?? "").includes("Este registro cambió"));
      assert.deepEqual(opened(page.panel()), { kind: "receipt", receiptId: "rcpt-uno" });
      assert.deepEqual(page.toasts(), []);
    } finally { await page.act(async () => page.root.unmount()); }
  });

  for (const refuse of [{ status: 403, code: "permission_denied" }, { status: 404, code: "business_unavailable" }]) {
    test(`lost access on Aceptar keeps the access line (${refuse.status} ${refuse.code})`, async () => {
      const page = await mount({ refuse });
      try {
        await page.open("rcpt-uno");
        await page.click("Aceptar", () => page.host.querySelector('[data-testid="receipt-load-error"]') !== null);
        assert.ok(page.host.querySelector('[data-testid="receipt-load-error"]')?.textContent?.includes("Este registro no está disponible con tu acceso actual."));
        assert.deepEqual(opened(page.panel()), { kind: "receipt", receiptId: "rcpt-uno" });
        assert.deepEqual(page.toasts(), []);
      } finally { await page.act(async () => page.root.unmount()); }
    });
  }
});

describe("opening and moving between records from the list on screen", () => {
  test("a prepared row opens with its dossier and its preview asked together, and no receipt read", async () => {
    const page = await mount();
    try {
      const receipts = page.receiptReads();
      await page.open("rcpt-uno");
      assert.equal(page.receiptReads(), receipts, "the row already names the draft, its version and the seen cursor");
      assert.equal(page.dossierReads[0], "draft-rcpt-uno");
      assert.equal(page.sourceReads[0], "rcpt-uno:preview", "the preview is asked beside the dossier, not after it");
    } finally { await page.act(async () => page.root.unmount()); }
  });

  test("the next record shows from the dossier and preview read while the open one was on screen", async () => {
    const page = await mount();
    try {
      await page.open("rcpt-uno", RUN);
      await page.settle(() => page.dossierReads.includes("draft-rcpt-dos") && page.sourceReads.includes("rcpt-dos:preview"));
      const reads = page.sourceReads.length;
      const next = page.host.querySelector<HTMLButtonElement>('[data-testid="receipt-place"] button[aria-keyshortcuts*="ArrowDown"]');
      assert.ok(next, "the next arrow is on the page");
      await page.act(async () => next.click());
      assert.equal(page.heading(), "Dos", "the next record is on screen in the same frame as the click");
      assert.ok(page.host.querySelector('[data-testid="receipt-review-fields"] [data-fact="counterparty"]'), "its fields are drawn, not a loading frame");
      await page.settle(() => false);
      assert.equal(page.sourceReads.filter((read) => read === "rcpt-dos:preview").length, 1, "its preview is not downloaded again");
      assert.ok(page.sourceReads.length >= reads);
    } finally { await page.act(async () => page.root.unmount()); }
  });

  test("the jump card lists the run from the rows already held, without reading a list", async () => {
    const page = await mount();
    try {
      await page.open("rcpt-uno", RUN);
      const lists = page.pageReads();
      const jump = page.host.querySelector<HTMLButtonElement>('[data-testid="dossier-jump"]');
      assert.ok(jump, "the place opens the jump card");
      await page.act(async () => jump.click());
      const rows = [...page.host.querySelectorAll('[data-testid="dossier-jump-card"] [role="option"]')].map((row) => row.textContent);
      assert.equal(rows.length, 3, "every receipt of the run is listed at once");
      assert.ok(rows[0]?.includes("Uno"));
      assert.equal(page.pageReads(), lists, "the card asked the server for nothing");
    } finally { await page.act(async () => page.root.unmount()); }
  });
});

test("Crear keeps the Bandeja position, arrows and Aceptar y siguiente; a refusal opens the failed child", async () => {
  const page = await mount({ width: 390, bundle: true, refuse: { status: 422, code: "unresolved_facts" }, hold: "approval" });
  const place = () => page.host.querySelector('[data-testid="receipt-place"]')?.textContent?.trim();
  const go = (key: string) => [...page.host.querySelectorAll<HTMLButtonElement>('[data-testid="receipt-place"] button')]
    .find(button => button.getAttribute("aria-keyshortcuts")?.includes(key));
  try {
    await page.act(async () => page.workspace().openPanel({ kind: "inbox" }));
    await page.settle(() => receptionRows(page.host).length === 3);
    const parent = receptionRows(page.host).find(row => row.textContent?.includes("Dos"));
    const open = parent?.querySelector("button");
    if (!open) throw new Error("the parent row is not on screen");
    await page.act(async () => open.click());
    await page.settle(() => page.button("Crear 2 documentos") !== null);
    assert.equal(place(), "2 de 3");
    await page.click("Crear 2 documentos", () => page.heading() === "Compra primera");
    assert.equal(place(), "2 de 4");
    assert.equal(go("ArrowUp")?.disabled, false);
    assert.equal(go("ArrowDown")?.disabled, false);
    const reads = page.receiptReads();
    await page.click("Aceptar y siguiente", () => page.heading() === "Compra segunda");
    assert.equal(place(), "3 de 4");
    assert.equal(page.approvals[0][0], "child-z");
    const failure = () => page.host.querySelector('[data-testid="accept-failed"]');
    await page.release(() => Boolean(failure()));
    assert.match(failure()?.textContent ?? "", /Compra primera/);
    const returnToFailed = [...(failure()?.querySelectorAll("button") ?? [])].find(button => button.textContent === "Abrir registro");
    if (!returnToFailed) throw new Error("the failed document has no open button");
    await page.act(async () => returnToFailed.click());
    await page.settle(() => page.heading() === "Compra primera");
    const target = page.panel();
    assert.equal(target.kind === "draft" && target.draftId, "child-z");
    assert.equal(page.receiptReads(), reads, "neither child opened through a receipt read");
  } finally { await page.act(async () => page.root.unmount()); }
});
