import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, describe, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessCapture, ReceiptSummary } from "@/lib/business-api";
import type { BusinessDataSource } from "@/components/business-app/business-data";
import type { BusinessPanelState } from "@/components/business-app/BusinessWorkspace";
import { designServerFieldsReception as receptionEvidence } from "../e2e/support/design-server-fields-reception";
import { receptionRows, rowState, rowTitles, receptionTab, tabCount } from "./support/reception";
import { noteGroup } from "@/components/business-app/fixture-server-rules";

// The real workspace and panel router over the sample source. The sample's
// Bandeja holds Ferretería La Esquina and IMG_2209 as new since the last
// visit, Papelería Central to review, and IMG_2209 (unreadable), IMG_2215
// and colmado-oct with a problem. colmado-oct arrived by email.
let search = "";
mock.module("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(search),
  useRouter: () => ({ push: () => undefined, replace: () => undefined }),
  usePathname: () => "/biz",
}));

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 800, height: 900 });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => {
  await GlobalRegistrator.unregister();
});

const unmounts: (() => Promise<void>)[] = [];
afterEach(async () => {
  while (unmounts.length) await unmounts.pop()!();
  document.body.innerHTML = "";
  search = "";
});

const note = (draft_id: string, text: string, received_at: string): BusinessCapture =>
  ({ draft_id, version: 2, revision: 1, source_id: `${draft_id}-1`, text, received_at, review_state: "open", bandeja_group: noteGroup("open", draft_id, 2) });

async function mount({ width = 800, overrides = () => ({}), panel, setupGuide = false }: { width?: number; overrides?: (fixture: BusinessDataSource) => Partial<BusinessDataSource>; panel?: BusinessPanelState; setupGuide?: boolean } = {}) {
  window.history.replaceState(null, "", "/biz");
  (window as unknown as { happyDOM: { setViewport: (size: { width: number; height: number }) => void } }).happyDOM.setViewport({ width, height: 900 });
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const spanish = (await import("@/public/locales/es-419/common.json")).default;
  const { BusinessWorkspaceProvider, useBusiness } = await import("@/components/business-app/BusinessWorkspace");
  const { ToastBoundary } = await import("@/components/business-app/foundation/ToastViewport");
  const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const BusinessPanel = (await import("@/components/business-app/BusinessPanel")).default;
  const { SidebarSetup } = await import("@/components/business-app/inicio/HomeSetup");
  const { setChosenGrant } = await import("@/lib/business-grant");
  const { clearToasts } = await import("@/components/business-app/foundation/toasts");
  setChosenGrant(null);
  // The toast store outlives a test file; another file's error toast must not show here.
  clearToasts();
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
  const fixture = createFixtureBusinessDataSource();
  const source = { ...fixture, captures: async () => ({ items: [] }), ...overrides(fixture) };
  let api: ReturnType<typeof useBusiness> | null = null;
  function Probe() {
    api = useBusiness();
    return <>{setupGuide ? <SidebarSetup collapsed={false} /> : null}<BusinessPanel /></>;
  }
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => {
    root.render(
      <I18nextProvider i18n={i18n}>
        <BusinessConsentTestProvider accepted>
          <ToastBoundary><BusinessWorkspaceProvider source={source as BusinessDataSource}>
            <Probe />
          </BusinessWorkspaceProvider></ToastBoundary>
        </BusinessConsentTestProvider>
      </I18nextProvider>,
    );
  });
  unmounts.push(() => act(async () => root.unmount()));
  const settle = async (done: () => boolean, what: string) => {
    for (let i = 0; i < 80; i += 1) {
      await act(async () => { await new Promise((resolve) => setTimeout(resolve, 25)); });
      if (done()) return;
    }
    throw new Error(`timed out waiting for ${what}: ${document.body.textContent?.slice(0, 300)}`);
  };
  const segment = receptionTab.bind(null, host);
  const names = (within: ParentNode = host) => rowTitles(within);
  const choose = async (key: "all" | "attention" | "listos") => {
    await act(async () => segment(key)!.click());
    assert.equal(segment(key)?.getAttribute("aria-selected"), "true");
  };
  const open = (next: BusinessPanelState) => act(async () => api!.openPanel(next));
  if (panel) await open(panel);
  return { act, host, settle, segment, names, choose, open, api: () => api! };
}

const inboxReady = (page: Awaited<ReturnType<typeof mount>>) =>
  page.settle(() => receptionRows(page.host).length > 0, "the Bandeja rows");

const failureOf = (page: { host: HTMLElement }) => page.host.querySelector<HTMLElement>('[role="alert"]');
const FAILED = "No pudimos cargar tus notas ni tus correos.";

test("two created documents keep independent rows; the draft owns the open and delete while the upload owns the preview", async () => {
  const calls: string[] = [];
  const page = await mount({ panel: { kind: "inbox" }, overrides: fixture => ({
    receiptPage: async () => {
      const base = await fixture.receipt("rcpt-confirmed");
      const items = ["Primero", "Segundo"].map((title, i) => ({
        ...base, title, id: `child-${i}`, source_receipt_id: "shared", filename: "lote.pdf",
        bandeja_group: { group: null, reason: null, label: "accepted" as const, draft_id: null, version: null },
      }));
      return { items, activity: { reading_count: 0, unread_count: 0, presentation: "none", pending_review_count: 0, ready_to_review_count: 0, bandeja_attention_count: 0, bandeja_listo_count: 0, confirmed_count: 2, dismissed_count: 0 } };
    },
    emailDeliveries: async () => [],
    receipt: async id => { calls.push(id); return fixture.receipt("rcpt-confirmed"); },
    dossier: async id => ({ ...await fixture.dossier((await fixture.receipt("rcpt-confirmed")).draft_id!), draft_id: id }),
  }) });
  await inboxReady(page);
  assert.deepEqual(page.names().sort(), ["Primero", "Segundo"]);
  const control = [...page.host.querySelectorAll("button")].find(b => b.textContent?.includes("Segundo"));
  if (!control) throw new Error("missing document");
  await page.act(async () => control.click());
  const panel = page.api().panel;
  assert.equal(panel.kind, "draft", JSON.stringify(panel));
  assert.equal(panel.draftId, "child-1");
  assert.deepEqual(calls, []);
  const { receiptDeleteTarget } = await import("@/components/business-app/DocumentDeleteControls");
  const { preloadReceiptPreview } = await import("@/components/business-app/useReceiptSource");
  const row = { id: "child-1", source_receipt_id: "shared", preview_media_type: "image/png" } as ReceiptSummary;
  const target = receiptDeleteTarget(row, null, "");
  assert.equal(target.id, "child-1");
  assert.equal(target.receipt?.id, "shared");
  const source = { ...page.api().source, receiptSource: async (id: string) => {
    calls.push(id);
    return new Blob(["image"]);
  } };
  await Promise.all([row, { ...row, id: "child-0" }].map(item =>
    preloadReceiptPreview(source, "member", page.api().chosen, item),
  ));
  assert.deepEqual(calls, ["shared"]);
});

describe("the Bandeja views", () => {
  test("the evidence selectors keep a confirmed receipt reachable from Todos after an empty review view", async () => {
    const page = await mount({
      panel: { kind: "inbox" },
      overrides: (fixture) => ({
        receiptPage: async () => ({
          items: [await fixture.receipt("rcpt-confirmed")],
          activity: { reading_count: 0, unread_count: 0, presentation: "none", pending_review_count: 0, ready_to_review_count: 0, bandeja_attention_count: 0, bandeja_listo_count: 0, confirmed_count: 1, dismissed_count: 0 },
        }),
        emailDeliveries: async () => [],
      }),
    });
    await inboxReady(page);
    const reception = page.host.querySelector(receptionEvidence.root);
    assert.ok(reception, "the live Reception is mounted");
    const views = reception.querySelector(receptionEvidence.views);
    assert.ok(views, "the evidence script can find the Bandeja views");
    assert.equal(views.getAttribute("role"), "tablist");
    assert.equal(views.getAttribute("aria-label"), "Vistas de Bandeja");
    const tab = (key: keyof typeof receptionEvidence.tabs) => views.querySelector<HTMLButtonElement>(receptionEvidence.tabs[key]);
    assert.equal(tab("all")?.getAttribute("aria-selected"), "true");
    for (const [key, label] of [["attention", "Por resolver"], ["listos", "Listos"]] as const) {
      assert.equal(tab(key)?.textContent, `${label}0`);
    }
    assert.equal(reception.querySelectorAll(receptionEvidence.alert).length, 0);
    assert.equal(reception.querySelectorAll(receptionEvidence.empty).length, 0);
    assert.equal(reception.querySelectorAll(receptionEvidence.row).length, 1);
    assert.ok(reception.querySelector(receptionEvidence.row)?.textContent?.includes("Nube Hosting"));
    await page.act(async () => tab("listos")!.click());
    assert.equal(tab("listos")?.getAttribute("aria-selected"), "true");
    const empty = reception.querySelector(receptionEvidence.empty);
    assert.equal(empty?.getAttribute("data-empty-kind"), "done");
    assert.equal(empty?.querySelector("h3")?.textContent, "No hay documentos listos");
    assert.equal(reception.querySelectorAll(receptionEvidence.row).length, 0);
    assert.doesNotMatch(empty?.textContent ?? "", /Ver todo/, "the tabs and Todas las fechas already lead back");
    await page.act(async () => tab("all")!.click());
    assert.equal(tab("all")?.getAttribute("aria-selected"), "true");
    assert.equal(reception.querySelectorAll(receptionEvidence.empty).length, 0);
    assert.equal(reception.querySelectorAll(receptionEvidence.row).length, 1);
    assert.ok(reception.querySelector(receptionEvidence.row)?.textContent?.includes("Nube Hosting"));
  });

  test("Todos opens first; each view lists its arrivals newest first and shows the server's count", async () => {
    const page = await mount({ panel: { kind: "inbox" } });
    await inboxReady(page);
    assert.equal(page.segment("all")?.getAttribute("aria-selected"), "true", "Todos is the first view");
    assert.deepEqual(["attention", "listos"].map((key) => tabCount(page.host, key as "attention")), ["12", "5"], "a row still being read is in neither");
    await page.choose("listos");
    assert.deepEqual(page.names(), ["Imprenta Caribe", "Gasolinera Ruta 3", "Suplidora Duarte", "Repuestos El Cibao", "Limpieza Total"]);
    await page.choose("attention");
    assert.equal(page.names().length, 11, "the note the server counts comes from the notes list, which this mount leaves empty");
    assert.ok(page.names().includes("Boletín semanal"), "an email that brought no receipt");
    assert.ok(page.names().includes("Colmado La Bendición"), "a receipt the server has not confirmed");
    assert.equal(page.names().includes("Imprenta Caribe"), false);
    await page.choose("all");
    assert.equal(page.names().length, 19, "every receipt, plus the three emails that are rows of their own");
  });

  test("a tab with nothing in it says so and offers no Ver todo", async () => {
    const page = await mount({
      panel: { kind: "inbox" },
      overrides: (fixture) => ({
        receiptPage: async (view) => {
          const shown = await fixture.receiptPage!(view);
          return { ...shown, items: shown.items.filter((item) => item.bandeja_group?.group !== "listo") };
        },
        emailDeliveries: async () => [],
      }),
    });
    await inboxReady(page);
    await page.choose("listos");
    const empty = page.host.querySelector('[data-testid="reception-empty"]');
    assert.equal(empty?.getAttribute("data-empty-kind"), "done");
    assert.equal(empty?.querySelector("h3")?.textContent, "No hay documentos listos");
    assert.doesNotMatch(empty?.textContent ?? "", /Ver todo/);
    await page.choose("all");
    assert.ok(page.names().includes("Papelería Central"));
  });
});

describe("a list that did not load", () => {
  const NOTHING = { items: [], activity: { reading_count: 0, unread_count: 0, presentation: "none" as const, pending_review_count: 0, ready_to_review_count: 0, bandeja_attention_count: 0, bandeja_listo_count: 0 } };
  const failing = () => {
    const calls = { receipts: 0, notes: 0, emails: 0 };
    let fail = true;
    const overrides = () => ({
      receiptPage: async () => { calls.receipts += 1; return NOTHING; },
      captures: async () => { calls.notes += 1; if (fail) throw Object.assign(new Error("API error 500"), { status: 500, code: "internal_error" }); return { items: [] }; },
      emailDeliveries: async () => { calls.emails += 1; if (fail) throw Object.assign(new Error("API error 503"), { status: 503, code: "service_unavailable" }); return []; },
    });
    return { calls, overrides, recover: () => { fail = false; } };
  };

  test("never claims nothing to review: the failure is said once and no empty state shows in any view", async () => {
    const { overrides } = failing();
    const page = await mount({ panel: { kind: "inbox" }, overrides });
    await page.settle(() => failureOf(page)?.textContent?.includes(FAILED) === true, "the failure");
    assert.equal(page.host.querySelectorAll('[role="alert"]').length, 1, "one line, not one per list");
    assert.ok([...failureOf(page)!.querySelectorAll("button")].some((button) => button.textContent === "Reintentar"));
    for (const key of ["all", "attention", "listos"] as const) {
      await page.choose(key);
      assert.ok(page.host.querySelector('[data-testid="reception-empty"]') === null, `${key} claims no empty view`);
    }
  });

  test("the server's counts read - while a list is down, and come back once every list loaded", async () => {
    const { overrides, recover } = failing();
    const page = await mount({ panel: { kind: "inbox" }, overrides: () => ({ ...overrides(), receiptPage: async () => ({ ...NOTHING, activity: { ...NOTHING.activity, bandeja_attention_count: 3, bandeja_listo_count: 2 } }) }) });
    await page.settle(() => failureOf(page) !== null, "the failure");
    assert.equal(tabCount(page.host, "attention"), "-", "a 3 beside a list that failed would contradict it");
    assert.equal(tabCount(page.host, "listos"), "-");
    recover();
    await page.act(async () => [...failureOf(page)!.querySelectorAll("button")].find((button) => button.textContent === "Reintentar")!.click());
    await page.settle(() => tabCount(page.host, "attention") === "3", "the recovery");
    assert.equal(tabCount(page.host, "listos"), "2");
  });

  test("a count the server does not send reads -, never 0", async () => {
    const page = await mount({ panel: { kind: "inbox" }, overrides: () => ({ receiptPage: async () => ({ items: [], activity: null }), emailDeliveries: async () => [] }) });
    await page.settle(() => page.host.querySelector('[data-testid="reception-empty"]') !== null, "the settled list");
    assert.equal(tabCount(page.host, "attention"), "-");
    assert.equal(tabCount(page.host, "listos"), "-");
  });

  describe("a server reference", () => {
    const requestId = "4ea79978-ce17-4853-b232-b2a72f4c9ce7";
    const serverError = () => Object.assign(new Error("API error 500"), { status: 500, requestId });
    const reference = (page: { host: HTMLElement }) => failureOf(page)?.querySelector<HTMLButtonElement>('[data-testid="error-reference"]') ?? null;
    const assertShortAndCopyable = async (page: Awaited<ReturnType<typeof mount>>) => {
      const copied: string[] = [];
      Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: async (value: string) => { copied.push(value); } } });
      const shown = reference(page)!;
      assert.equal(shown.querySelector("[data-reference-short]")?.textContent, "Ref. 4ea79978");
      assert.equal(shown.title, requestId);
      assert.ok(shown.textContent?.includes(requestId), "the accessible name carries the full id");
      await page.act(async () => shown.click());
      assert.deepEqual(copied, [requestId]);
    };

    test("a notes failure reads short, keeps the full id in its title and copies the full id", async () => {
      const page = await mount({ panel: { kind: "inbox" }, overrides: () => ({ captures: async () => { throw serverError(); } }) });
      await page.settle(() => reference(page) !== null, "the reference");
      await assertShortAndCopyable(page);
    });

    test("an emails failure carries its reference", async () => {
      const page = await mount({ panel: { kind: "inbox" }, overrides: () => ({ emailDeliveries: async () => { throw serverError(); } }) });
      await page.settle(() => reference(page) !== null, "the reference");
      await assertShortAndCopyable(page);
    });

    test("a failed full read of the arrivals carries its reference", async () => {
      const page = await mount({ panel: { kind: "inbox" }, overrides: fixture => ({ receiptPage: async (view, signal) => { if (view === "all") throw serverError(); return fixture.receiptPage!(view, signal); } }) });
      await page.settle(() => reference(page) !== null, "the reference");
      await assertShortAndCopyable(page);
    });
  });

  describe("the line names the list that failed", () => {
    const SERVER = () => Object.assign(new Error("API error 500"), { status: 500, code: "internal_error" });
    const EMAIL_OFF = () => Object.assign(new Error("Email receiving is unavailable."), { status: 503, code: "email_capture_unavailable" });
    const line = (page: { host: HTMLElement }) => failureOf(page)?.querySelector("p")?.textContent ?? "";
    test("only the notes failed", async () => {
      const page = await mount({ panel: { kind: "inbox" }, overrides: () => ({ receiptPage: async () => NOTHING, captures: async () => { throw SERVER(); } }) });
      await page.settle(() => failureOf(page) !== null, "the failure");
      assert.match(line(page), /^No pudimos cargar tus notas\./);
      assert.doesNotMatch(line(page), /correos|todo el contenido/);
    });
    test("only the emails failed", async () => {
      const page = await mount({ panel: { kind: "inbox" }, overrides: () => ({ receiptPage: async () => NOTHING, emailDeliveries: async () => { throw SERVER(); } }) });
      await page.settle(() => failureOf(page) !== null, "the failure");
      assert.match(line(page), /^No pudimos cargar tus correos\./);
      assert.doesNotMatch(line(page), /notas|todo el contenido/);
    });
    test("refused email capture names the emails and keeps the contact line", async () => {
      const page = await mount({ panel: { kind: "inbox" }, overrides: () => ({ receiptPage: async () => NOTHING, emailDeliveries: async () => { throw EMAIL_OFF(); } }) });
      await page.settle(() => failureOf(page) !== null, "the failure");
      assert.match(line(page), /^No pudimos cargar tus correos\./);
      assert.match(line(page), /escríbenos a hola@cuadrao\.ai/);
      assert.equal([...failureOf(page)!.querySelectorAll("button")].some((button) => button.textContent === "Reintentar"), false);
    });
    test("a failed read of the arrivals keeps the general line", async () => {
      const page = await mount({ panel: { kind: "inbox" }, overrides: fixture => ({ receiptPage: async (view, signal) => { if (view === "all") throw SERVER(); return fixture.receiptPage!(view, signal); } }) });
      await page.settle(() => failureOf(page) !== null, "the failure");
      assert.match(line(page), /^No pudimos cargar todo el contenido\./);
    });
  });

  test("Reintentar asks again only for the lists that failed, and their recovery shows the true empty state", async () => {
    const { calls, overrides, recover } = failing();
    const page = await mount({ panel: { kind: "inbox" }, overrides });
    await page.settle(() => Boolean(page.api().records.emailsFailure) && failureOf(page) !== null, "the email failure in the settled Bandeja");
    const before = { ...calls };
    recover();
    const retry = [...failureOf(page)!.querySelectorAll("button")].find((button) => button.textContent === "Reintentar")!;
    await page.act(async () => retry.click());
    await page.settle(() => page.host.querySelector('[data-testid="reception-empty"]') !== null, "the true empty state");
    assert.equal(page.host.querySelector('[data-testid="reception-empty"]')?.getAttribute("data-empty-kind"), "first_run");
    assert.ok(failureOf(page) === null);
    assert.equal(calls.receipts, before.receipts, "the receipts loaded, so the Bandeja does not ask for them again");
    assert.equal(calls.notes, before.notes + 1);
    assert.equal(calls.emails, before.emails + 1);
  });
});

test("a notes outage beside a refused email channel retries only the notes", async () => {
  const calls = { notes: 0, emails: 0 };
  let notesDown = true;
  const page = await mount({ panel: { kind: "inbox" }, overrides: () => ({
    captures: async () => {
      calls.notes += 1;
      if (notesDown) throw Object.assign(new Error("API error 500"), { status: 500, code: "internal_error" });
      return { items: [] };
    },
    emailDeliveries: async () => {
      calls.emails += 1;
      throw Object.assign(new Error("Email receiving is unavailable."), { status: 503, code: "email_capture_unavailable" });
    },
  }) });
  await page.settle(() => Boolean(page.api().records.emailsFailure) && failureOf(page) !== null, "the email and notes failures");
  const retry = () => [...failureOf(page)!.querySelectorAll("button")].find(button => button.textContent === "Reintentar");
  assert.ok(retry());
  assert.doesNotMatch(failureOf(page)!.textContent ?? "", /escríbenos/);
  const before = { ...calls };
  notesDown = false;
  await page.act(async () => retry()!.click());
  await page.settle(() => calls.notes > before.notes && !page.api().records.notesFailure, "the recovered notes");
  assert.equal(calls.emails, before.emails);
  assert.ok(retry() === undefined);
  assert.match(failureOf(page)!.textContent ?? "", /escríbenos a hola@cuadrao\.ai/);
});

describe("what arrived since the last visit", () => {
  const unseen = (page: { host: HTMLElement }) => receptionRows(page.host).filter((row) => row.dataset.unseen === "true").map((row) => rowTitles(row.parentElement!)[[...row.parentElement!.children].indexOf(row)]);

  test("receipts the server marks unread carry the No visto dot, and nothing else does", async () => {
    const page = await mount({ panel: { kind: "inbox" } });
    await inboxReady(page);
    assert.deepEqual(unseen(page).sort(), ["Ferretería La Esquina", "IMG_2209.jpg"]);
  });

  test("with nothing unread no row carries the dot", async () => {
    const page = await mount({
      panel: { kind: "inbox" },
      overrides: (fixture) => ({
        receiptPage: async (view) => {
          const shown = await fixture.receiptPage!(view);
          return { ...shown, items: shown.items.map((item): ReceiptSummary => ({ ...item, activity: item.activity ? { ...item.activity, unread: false } : item.activity })) };
        },
      }),
    });
    await inboxReady(page);
    assert.deepEqual(unseen(page), []);
  });
});

describe("typed notes in the list", () => {
  const NOTES = [
    note("draft-a", "Ayer compré pintura para el taller.", "2000-01-02T14:00:00Z"),
    { ...note("draft-a", "Pagué con mi dinero.", "2000-01-02T15:30:00Z"), earlier_count: 1 },
  ];
  const noteRows = (page: { host: HTMLElement }) => receptionRows(page.host).filter((row) => row.dataset.kind === "note");

  test("an open note needs attention with its latest words, and its row opens the draft", async () => {
    const page = await mount({
      panel: { kind: "inbox" },
      overrides: (fixture) => ({
        captures: async () => ({ items: NOTES }),
        // The row's target is under test, not the draft's load: a draft the sample lacks would answer 404 and close.
        dossier: () => new Promise(() => undefined),
        receiptPage: async (view) => {
          const shown = await fixture.receiptPage!(view);
          return { ...shown, activity: shown.activity && { ...shown.activity, bandeja_attention_count: 15 } };
        },
      }),
    });
    await page.settle(() => noteRows(page).length === 1, "the note row");
    assert.equal(tabCount(page.host, "attention"), "15");
    const row = noteRows(page)[0];
    assert.ok(row.textContent?.includes("Pagué con mi dinero."));
    assert.ok(!row.textContent?.includes("Ayer compré pintura"), "one row per draft, its latest note");
    assert.equal(rowState(row), "Necesita atención");
    await page.choose("attention");
    assert.equal(noteRows(page).length, 1);
    assert.equal(rowState(noteRows(page)[0]), "Necesita atención");
    assert.doesNotMatch(noteRows(page)[0].textContent ?? "", /Nota escrita/, "the label alone, no reason");
    await page.choose("listos");
    assert.equal(noteRows(page).length, 0);
    await page.choose("all");
    await page.act(async () => noteRows(page)[0].querySelector<HTMLButtonElement>("button")!.click());
    const panel = page.api().panel;
    assert.ok(panel.kind === "draft");
    assert.deepEqual({ kind: panel.kind, draftId: panel.draftId, list: panel.list }, { kind: "draft", draftId: "draft-a", list: "inbox" });
  });

  test("a notes outage says so above the receipts it still lists", async () => {
    const page = await mount({ panel: { kind: "inbox" }, overrides: () => ({ captures: async () => { throw Object.assign(new Error("not served"), { status: 404 }); } }) });
    await page.settle(() => failureOf(page) !== null, "the notes failure");
    await page.settle(() => page.names().includes("Ferretería La Esquina"), "the receipts it still lists");
    assert.equal(page.host.querySelectorAll('[role="alert"]').length, 1);
    assert.equal(noteRows(page).length, 0);
  });

  test("the server's has_more, not a full page, says older notes wait in search", async () => {
    const many = Array.from({ length: 50 }, (_, index) => note(`draft-${index}`, `Nota ${index}`, `2000-01-01T00:${String(index).padStart(2, "0")}:00Z`));
    const full = await mount({ panel: { kind: "inbox" }, overrides: () => ({ captures: async () => ({ items: many, has_more: false }) }) });
    await full.settle(() => noteRows(full).length > 0, "the note rows");
    assert.ok(!full.host.textContent?.includes("Se muestran las últimas 50 notas guardadas."), "fifty notes and nothing past them is the whole list");
    while (unmounts.length) await unmounts.pop()!();
    document.body.innerHTML = "";
    const more = await mount({ panel: { kind: "inbox" }, overrides: () => ({ captures: async () => ({ items: many.slice(0, 3), has_more: true }) }) });
    await more.settle(() => noteRows(more).length > 0, "the note rows");
    assert.ok(more.host.textContent?.includes("Se muestran las últimas 50 notas guardadas."));
  });
});

describe("emails in the Bandeja", () => {
  // The sample's emails: the ferretería's and the colmado's each saved a receipt, the gas station's is still
  // being read, the boletín's zip could not be saved, and the farmacia's hit an inactive address and can be retried.
  const emailRows = (page: { host: HTMLElement }) => receptionRows(page.host).filter((row) => row.dataset.kind === "email");
  const emailRow = (page: { host: HTMLElement }, text: string) => emailRows(page).find((row) => row.textContent?.includes(text));
  const emailDetail = () => document.querySelector('[data-testid="email-detail"]');

  test("an email that brought no receipt is a Por resolver row with its sender, its subject and its label alone", async () => {
    const page = await mount({ panel: { kind: "inbox" } });
    await inboxReady(page);
    await page.choose("attention");
    assert.equal(emailRows(page).length, 2, "the two that brought none");
    for (const subject of ["Boletín semanal", "Factura Farmacia Carol"]) {
      const row = emailRow(page, subject)!;
      assert.equal(rowState(row), "Necesita atención");
      assert.doesNotMatch(row.textContent ?? "", /Este tipo de archivo no se puede guardar como documento|Esta dirección no está activa/, "why it brought nothing waits in the record");
    }
  });

  test("Todos lists every email that brought no receipt beside the receipts, and an email whose file became a receipt is no row of its own", async () => {
    const page = await mount({ panel: { kind: "inbox" } });
    await inboxReady(page);
    await page.settle(() => emailRows(page).length === 3, "the three email rows");
    assert.ok(emailRow(page, "Factura Ferretería La Esquina") === undefined, "the ferretería's email is its receipt");
    assert.ok(emailRow(page, "Recibo de combustible"), "the email still being read");
  });

  test("an email still being read says Leyendo on Todos, and is on neither other tab", async () => {
    const page = await mount({ panel: { kind: "inbox" } });
    await inboxReady(page);
    await page.choose("listos");
    assert.equal(emailRows(page).length, 0, "Listos holds no email");
    await page.choose("attention");
    assert.equal(emailRows(page).some((row) => row.textContent?.includes("Recibo de combustible")), false, "Por resolver holds no read still running");
    await page.choose("all");
    const reading = emailRows(page).find((row) => row.textContent?.includes("Recibo de combustible"));
    assert.ok(reading);
    assert.match(reading.textContent ?? "", /Leyendo…/);
  });

  test("on a desktop an email row opens the email in the tray beside the list", async () => {
    const page = await mount({ width: 1280, panel: { kind: "inbox" } });
    await inboxReady(page);
    await page.choose("attention");
    await page.act(async () => emailRow(page, "Boletín semanal")!.querySelector("button")!.click());
    await page.settle(() => emailDetail() !== null, "the email detail");
    assert.ok(page.host.querySelector('[role="tablist"]'), "the list stays beside it");
    assert.ok(emailDetail()!.closest('[data-testid="side-drawer"]'), "the record's tray");
    assert.ok(emailDetail()!.textContent?.includes("boletin.zip"));
  });

  test("on a phone an email is the whole page with a way back to the Bandeja", async () => {
    const page = await mount({ width: 390, panel: { kind: "email", emailId: "email-boletin" } });
    await page.settle(() => emailDetail() !== null, "the email detail");
    assert.ok(document.querySelector('[data-testid="side-drawer"]') === null);
    assert.equal(page.host.querySelector('[data-testid="email-record"] h2')?.textContent, "Correo de noticias@proveedor.example");
    const back = [...page.host.querySelectorAll<HTMLButtonElement>('[data-testid="email-record"] button')].find((button) => button.textContent === "Bandeja");
    assert.ok(back, "a way back");
    await page.act(async () => back.click());
    assert.deepEqual(page.api().panel, { kind: "inbox" });
  });

  test("Reintentar in the email dossier asks the server again and says so", async () => {
    const retried: string[] = [];
    const page = await mount({ width: 1280, panel: { kind: "inbox" }, overrides: () => ({ retryEmailDelivery: async (id: string) => { retried.push(id); return { id }; } }) });
    await inboxReady(page);
    await page.choose("attention");
    await page.act(async () => emailRow(page, "Factura Farmacia Carol")!.querySelector("button")!.click());
    await page.settle(() => [...document.querySelectorAll("button")].some((button) => button.textContent === "Reintentar"), "the dossier's Reintentar");
    await page.act(async () => [...document.querySelectorAll<HTMLButtonElement>("button")].find((button) => button.textContent === "Reintentar")!.click());
    await page.settle(() => retried.length === 1, "the retry request");
    assert.deepEqual(retried, ["email-farmacia"]);
  });

  test("a retry the server refuses says so in the dossier, with Reintentar still there, and shows no toast", async () => {
    let attempts = 0;
    const page = await mount({ width: 1280, panel: { kind: "inbox" }, overrides: () => ({ retryEmailDelivery: async (id: string) => { attempts += 1; if (attempts === 1) throw new Error("refused"); return { id }; } }) });
    await inboxReady(page);
    await page.choose("attention");
    await page.act(async () => emailRow(page, "Factura Farmacia Carol")!.querySelector("button")!.click());
    const dossier = () => document.querySelector('[data-testid="side-drawer"]')!;
    const retry = () => [...dossier().querySelectorAll("button")].find((button) => button.textContent === "Reintentar")!;
    await page.settle(() => dossier().querySelector("button") !== null && [...dossier().querySelectorAll("button")].some((button) => button.textContent === "Reintentar"), "the dossier's Reintentar");
    await page.act(async () => retry().click());
    await page.settle(() => dossier().querySelector('[role="alert"]') !== null, "the inline failure");
    assert.equal(dossier().querySelector('[role="alert"]')!.textContent, "No se pudo solicitar el reintento. Los adjuntos guardados no cambian.");
    assert.ok(document.querySelector('[data-testid="toast"]') === null, "the failure is in the dossier, not in a toast");
    assert.ok(retry(), "Reintentar is still there");
    await page.act(async () => retry().click());
    await page.settle(() => attempts === 2, "the second request");
    assert.ok(dossier().querySelector('[role="alert"]') === null, "asking again clears the failure");
  });

  test("a receipt that arrived by email says Llegó por correo · Ver correo, and Ver correo opens that email beside the list", async () => {
    const page = await mount({ width: 1280, panel: { kind: "inbox" } });
    await inboxReady(page);
    await page.open({ kind: "receipt", receiptId: "rcpt-ambiguous", list: "inbox" });
    await page.settle(() => document.querySelector('[data-testid="receipt-source-channel"]') !== null, "the record's source");
    const channel = document.querySelector('[data-testid="receipt-source-channel"]')!;
    assert.equal(channel.textContent, "Llegó por correo · Ver correo");
    await page.act(async () => channel.querySelector("button")!.click());
    assert.deepEqual(page.api().panel, { kind: "email", emailId: "email-colmado" });
    await page.settle(() => emailDetail() !== null, "the email detail");
    assert.ok(emailDetail()!.closest('[data-testid="side-drawer"]'), "the same tray");
    assert.ok(emailDetail()!.textContent?.includes("colmado-oct.jpg"));
  });

  test("an old link to one email opens that email, and an old Correos link lands on Reception with the sender list", async () => {
    search = "email=email-boletin";
    const linked = await mount({ width: 1280 });
    assert.deepEqual(linked.api().panel, { kind: "email", emailId: "email-boletin" });
    await linked.settle(() => emailDetail() !== null, "the linked email");
    search = "view=inbox&segment=emails";
    const old = await mount();
    assert.deepEqual(old.api().panel, { kind: "business", tab: "correo" });
    await old.settle(() => old.host.querySelector('[data-testid="email-senders"]') !== null, "the sender list");
  });
});

describe("the email history in Negocio", () => {
  test("Reception keeps the address visible and shows the sender list with history closed", async () => {
    const page = await mount({ panel: { kind: "business", tab: "correo" } });
    await page.settle(() => page.host.querySelector('[data-testid="email-copy-address"]') !== null, "the receiving address");
    await page.settle(() => page.host.querySelector('[data-testid="email-senders"]') !== null, "the sender list");
    assert.ok(page.host.querySelector('[data-testid="email-history"]') === null);
    assert.equal(page.host.textContent?.includes("Ver correos recibidos"), false);
  });
});

test("an old Novedades link lands on the Bandeja", async () => {
  search = "view=updates";
  const page = await mount();
  await inboxReady(page);
  assert.equal(page.api().panel.kind, "inbox");
  assert.equal(document.body.textContent?.includes("Novedades"), false);
});

for (const status of [500, 503]) test(`a failed workspace reread (${status}) keeps the open Bandeja until its next list check`, async () => {
  const originalFetch = globalThis.fetch;
  const originalNow = Date.now;
  let down = false;
  let asked = 0;
  let checks = 0;
  let failAt = false;
  globalThis.fetch = async () => Response.json({});
  try {
    const page = await mount({ panel: { kind: "inbox" }, overrides: (fixture) => ({
      mode: "live",
      workspace: async () => {
        asked += 1;
        if (down) {
          // The quiet 503 retry window elapsed before this read failed.
          failAt = true;
          throw Object.assign(new Error("Temporarily unavailable"), { status });
        }
        return fixture.workspace();
      },
      receiptChanges: async () => { checks += 1; return null; },
    }) });
    await inboxReady(page);
    await page.choose("listos");
    await page.settle(() => page.names().length > 0, "the ready receipts");
    const before = page.names();
    const list = page.host.querySelector('[data-testid="reception-preview"]');
    const initial = asked;
    if (status === 503) Date.now = () => originalNow() + (failAt ? 31_000 : 0);
    down = true;
    await page.act(async () => page.api().reload());
    await page.settle(() => asked > initial, "the failed workspace read");
    assert.ok(page.host.querySelector('[data-testid="reception-preview"]') === list, "the open list stays mounted");
    assert.deepEqual(page.names(), before);
    assert.equal(page.segment("listos")?.getAttribute("aria-selected"), "true");
    assert.ok(failureOf(page) === null, "a failed background read offers no message");
    down = false;
    Date.now = originalNow;
    const retry = asked;
    const previousChecks = checks;
    await page.act(async () => window.dispatchEvent(new Event("focus")));
    await page.settle(() => checks > previousChecks && asked > retry, "the next list check retries the failed read");
    assert.ok(page.host.querySelector('[data-testid="reception-preview"]') === list);
    assert.deepEqual(page.names(), before);
  } finally {
    globalThis.fetch = originalFetch;
    Date.now = originalNow;
  }
});

test("a failed reread of the emails keeps the rows and the open page-size menu", async () => {
  let failure: Error | null = null;
  const page = await mount({ panel: { kind: "inbox" }, overrides: (fixture) => ({
    receiptPage: async (view, signal) => {
      const result = await fixture.receiptPage!(view, signal);
      return { ...result, items: Array.from({ length: 30 }, (_, index) => ({ ...result.items[0], id: `sample-${index}`, title: `Documento ${index}` })) };
    },
    emailDeliveries: async () => {
      if (failure) throw failure;
      return fixture.emailDeliveries();
    },
  }) });
  await inboxReady(page);
  await page.settle(() => !!page.api().records.emails?.length, "the email rows");
  const sizeMenu = () => page.host.querySelector<HTMLButtonElement>('[data-testid="records-pagination"] button[aria-haspopup="dialog"]');
  await page.settle(() => !!sizeMenu(), "page size");
  const trigger = sizeMenu()!;
  await page.act(async () => trigger.click());
  assert.equal(trigger.getAttribute("aria-expanded"), "true");
  const before = page.names();
  failure = Object.assign(new Error("Temporarily unavailable"), { status: 500 });
  await page.act(async () => page.api().reload());
  await page.settle(() => !!page.api().records.emailsFailure, "the failed email list read");
  assert.ok(sizeMenu() === trigger, "the open menu stays");
  assert.equal(trigger.getAttribute("aria-expanded"), "true");
  assert.deepEqual(page.names(), before, "rows already loaded stay");
  failure = Object.assign(new Error("Not allowed"), { status: 403 });
  await page.act(async () => page.api().reload());
  await page.settle(() => page.api().records.emails?.length === 0, "a refusal removes the email rows");
});

test("a failed setup reread keeps the open guide and retries with the next list check", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => Response.json({});
  let status: number | null = null;
  let calls = 0;
  try {
    const page = await mount({ setupGuide: true, overrides: () => ({
      mode: "live",
      setup: async () => {
        calls += 1;
        if (status !== null) throw Object.assign(new Error("Setup read failed"), { status });
        return { steps: [{ key: "created", done: true, required: true }, { key: "fiscal_identity", done: false, required: true }] };
      },
      receiptChanges: async () => null,
    }) });
    await page.settle(() => !!page.host.querySelector('[data-testid="sidebar-setup"]'), "setup card");
    await page.act(async () => page.host.querySelector<HTMLButtonElement>('[data-testid="sidebar-setup"]')!.click());
    const guide = () => document.querySelector('[data-testid="home-setup-panel"]');
    const open = guide();
    assert.ok(open);
    const before = calls;
    status = 500;
    await page.act(async () => page.api().reload());
    await page.settle(() => calls > before, "a failed setup reread");
    assert.ok(guide() === open, "the guide stays open and keeps the last answer");
    status = null;
    const retry = calls;
    await page.act(async () => window.dispatchEvent(new Event("focus")));
    await page.settle(() => calls > retry, "retry on a list check");
    assert.ok(guide() === open);
    status = 403;
    const refused = calls;
    await page.act(async () => page.api().reload());
    await page.settle(() => calls > refused && guide() === null, "the server's refusal removes the guide");
  } finally { globalThis.fetch = originalFetch; }
});

test("a passing notes reread failure keeps the notes already visible", async () => {
  let down = false;
  const page = await mount({ panel: { kind: "inbox" }, overrides: () => ({
    captures: async () => {
      if (down) throw Object.assign(new Error("Temporarily unavailable"), { status: 500 });
      return { items: [note("kept-note", "Nota de prueba", new Date().toISOString())] };
    },
  }) });
  await page.settle(() => page.host.textContent?.includes("Nota de prueba") === true, "the note row");
  down = true;
  await page.act(async () => page.api().reload());
  await page.settle(() => !!page.api().records.notesFailure, "the failed notes reread");
  assert.ok(page.host.textContent?.includes("Nota de prueba"), "the last answered note stays visible");
});
