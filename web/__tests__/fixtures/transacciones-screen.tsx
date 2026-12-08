import { afterAll, afterEach, beforeAll, beforeEach, mock } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessDataSource } from "@/components/business-app/business-data";
import type { TransaccionesSource } from "@/components/business-app/transacciones/transacciones-model";
import { keepOwnListSearch } from "./own-list-search";
import { translate, type TestLanguage } from "../support/i18n-instance";

export async function transaccionesScreenFixture() {
  await keepOwnListSearch();

  // The real workspace over the sample source: the rail, the top bar and the
  // panel router, with Transacciones' igualar parts behind their gate.
  let search = "";
  mock.module("next/navigation", () => ({
    useSearchParams: () => new URLSearchParams(search),
    useRouter: () => ({ push: () => undefined, replace: () => undefined }),
    usePathname: () => "/biz",
  }));

  /** The person's profile, standing in for `GET` and `PATCH /me`. */
  const profile = { stored: "normal" as unknown, writes: [] as string[], refuse: false };

  beforeAll(() => {
    GlobalRegistrator.register({ url: "http://localhost/biz", width: 1440, height: 900 });
    (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  });
  afterAll(async () => {
    await GlobalRegistrator.unregister();
  });

  const unmounts: (() => Promise<void>)[] = [];
  beforeEach(async () => {
    Object.assign(profile, { stored: "normal", writes: [], refuse: false });
    // Another file in the same run may have kept a currency for the own Business.
    (await import("@/lib/business-currency-view")).resetCurrencyViews();
    (await import("@/components/business-app/transacciones/table-density")).resetTableDensity({
      read: async () => profile.stored,
      write: async (next) => {
        profile.writes.push(next);
        if (profile.refuse) throw Object.assign(new Error("refused"), { status: 503 });
        profile.stored = next;
      },
    });
  });
  afterEach(async () => {
    while (unmounts.length) await unmounts.pop()!();
    (await import("@/components/layout/overlayStack")).resetOverlayStack();
    (await import("@/components/business-app/foundation/toasts")).clearToasts();
    (await import("@/lib/business-currency-view")).resetCurrencyViews();
    document.body.innerHTML = "";
    search = "";
  });

  async function mount({ enabled = true, width = 1440, language = "es-419", transacciones, view = "transactions", porIgualarCount, businessCurrency, recordsDefaultCurrency = "DOP", expenseRead, searchListMatches }: { expenseRead?: BusinessDataSource["expense"]; searchListMatches?: BusinessDataSource["searchListMatches"]; enabled?: boolean; width?: number; language?: TestLanguage; transacciones?: TransaccionesSource; view?: string | null; porIgualarCount?: number | null; businessCurrency?: string; recordsDefaultCurrency?: string } = {}) {
    (window as unknown as { happyDOM: { setViewport: (size: { width: number; height: number }) => void } }).happyDOM.setViewport({ width, height: 900 });
    search = view ? `view=${view}` : "";
    const { act } = await import("react");
    const { createRoot } = await import("react-dom/client");
    const { I18nextProvider } = await import("react-i18next");
    const { BusinessWorkspaceProvider, useBusiness } = await import("@/components/business-app/BusinessWorkspace");
    const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
    const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
    const { IgualarGate } = await import("@/components/business-app/transacciones/transacciones-gate");
    const { TransaccionesSourceOverride } = await import("@/components/business-app/transacciones/useTransacciones");
    const BusinessPanel = (await import("@/components/business-app/BusinessPanel")).default;
    const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
    const { useChatWorkspace } = await import("@/components/chat/ChatWorkspace");
    const { setChosenGrant } = await import("@/lib/business-grant");
    setChosenGrant(null);
    const i18n = await translate(language);
    const fixture = createFixtureBusinessDataSource({ chatAvailable: false });
    const source = {
      ...fixture,
      ...(expenseRead ? { expense: expenseRead } : {}),
      searchListMatches,
      // The Business currency only when a test names it; without it the table lists every currency, as with an older server.
      workspace: async () => {
        const workspace: Record<string, unknown> = { ...(await fixture.workspace()) };
        delete workspace.currency;
        workspace.records_default_currency = recordsDefaultCurrency;
        return businessCurrency ? { ...workspace, currency: businessCurrency } : workspace;
      },
      captures: async () => ({ items: [] }),
      receiptPage: porIgualarCount === undefined ? fixture.receiptPage : async (view: "inbox" | "all") => {
        const page = await fixture.receiptPage!(view);
        return { ...page, activity: page.activity ? { ...page.activity, por_igualar_count: porIgualarCount } : page.activity };
      },
    };
    const below = width < 720;
    const shell = { currentView: "workspace", conversationId: null, isBelowTablet: below, sidebarCollapsed: false, showWorkspace: () => undefined, newChat: () => undefined, prepareQuestion: () => undefined, openSearch: undefined };
    let api: ReturnType<typeof useBusiness> | null = null;
    function Chrome() {
      const workspace = useChatWorkspace();
      return (
        <>
          <aside data-testid="rail">{workspace?.sidebarNav?.(shell as never)}</aside>
          <header data-testid="top-bar">{below ? null : workspace?.headerSearch?.(shell as never)}{workspace?.headerActions?.(shell as never)}</header>
          {below ? <footer data-testid="tabs">{workspace?.bottomNavigation?.(shell as never)}</footer> : null}
        </>
      );
    }
    function Probe() {
      api = useBusiness();
      return <div data-testid="screen"><BusinessPanel /></div>;
    }
    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    const panel = (
      <BusinessWorkspaceProvider source={source as unknown as BusinessDataSource}>
        <Chrome />
        <Probe />
        <ToastViewport />
      </BusinessWorkspaceProvider>
    );
    await act(async () => root.render(
      <I18nextProvider i18n={i18n}>
        <BusinessConsentTestProvider accepted>
          <IgualarGate enabled={enabled}>
            {transacciones ? <TransaccionesSourceOverride source={transacciones}>{panel}</TransaccionesSourceOverride> : panel}
          </IgualarGate>
        </BusinessConsentTestProvider>
      </I18nextProvider>,
    ));
    let mounted = true;
    const unmount = async () => { if (mounted) { mounted = false; await act(async () => root.unmount()); } };
    unmounts.push(unmount);
    const settle = async (done: () => boolean, what: string) => {
      for (let i = 0; i < 80; i += 1) {
        await act(async () => { await new Promise((resolve) => setTimeout(resolve, 25)); });
        if (done()) return;
      }
      throw new Error(`timed out waiting for ${what}: ${document.body.textContent?.slice(0, 400)}`);
    };
    const screen = () => host.querySelector<HTMLElement>('[data-testid="transacciones"]');
    const grid = () => document.querySelector<HTMLElement>('[data-testid="transacciones-grid"]');
    const row = (id: string) => document.querySelector<HTMLElement>(`[data-movement-id="${id}"]`);
    const records = () => [...document.querySelectorAll<HTMLElement>("[data-record-id]")];
    const rows = () => [...document.querySelectorAll<HTMLElement>("[data-movement-id]")];
    const segment = (key: string) => document.querySelector<HTMLButtonElement>(`[data-testid="transacciones-segments"] [data-segment="${key}"]`);
    const ready = () => settle(() => rows().length > 0, "the movements");
    const click = (node: Element | null) => act(async () => { (node as HTMLElement).click(); });
    const key = (target: Element, value: string) => act(async () => { target.dispatchEvent(new KeyboardEvent("keydown", { key: value, bubbles: true, cancelable: true })); });
    const body = () => document.body.textContent ?? "";
    return { act, host, screen, grid, row, rows, records, segment, ready, settle, click, key, body, unmount, api: () => api!, setRecordsDefaultCurrency: (currency: "DOP" | "USD" | "EUR") => { recordsDefaultCurrency = currency; } };
  }

  async function chooseRecordKind(page: Awaited<ReturnType<typeof mount>>, kind: "gasto" | "venta") {
    await page.click(document.querySelector(`#records-type-${kind}`));
  }

  const EMPTY_OVERVIEW = { from: "2026-10-01", to: "2026-10-20", today: "2026-10-20", totals: [], last_received_at: null, last_confirmed_at: null, outside_period_count: 0, outside_period_latest_on: null };

  type Saved = Parameters<typeof import("@/components/business-app/transacciones/transacciones-adapter")["createRecordsTransaccionesSource"]>[0]["expenses"] extends (...args: never[]) => Promise<infer T> ? T : never;

  async function recordsOf(expenses: Saved, overview: object = EMPTY_OVERVIEW, ventas: Saved = []) {
    const { createRecordsTransaccionesSource } = await import("@/components/business-app/transacciones/transacciones-adapter");
    return createRecordsTransaccionesSource({ expenses: async () => expenses, ventas: async () => ventas, overview: async () => ({ ...EMPTY_OVERVIEW, ...overview }), workspace: async () => ({ accounts: [] }), ownerFunds: "Dinero del dueño" });
  }
  return { mount, chooseRecordKind, profile, recordsOf };
}
