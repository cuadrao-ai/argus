import assert from "node:assert/strict";
import { afterAll, beforeAll, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessWorkspaceInfo } from "@/lib/business-api";

// Feature off means gone: with every server switch off, the live workspace sends no request for an off feature,
// on its first load, on a reload (a new revision), when the tab comes back, and from a link that names one.
let search = "";
mock.module("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(search),
  useRouter: () => ({ push: () => undefined, replace: () => undefined }),
  usePathname: () => "/biz",
}));

/** Each off feature's requests: data source methods and API paths. A typed note on an existing draft and the
 * list of saved notes stay by the typed-notes switch's contract, so only a note that starts a draft is here. */
const OFF_FEATURES = {
  email: { methods: ["emailIntake", "createEmailAddress", "emailDeliveries", "emailDelivery", "retryEmailDelivery"], paths: [/\/business\/email(\/|$|\?)/, /\/webhooks\/resend/] },
  whatsapp: { methods: [], paths: [/\/whatsapp\//] },
  notifications: { methods: [], paths: [/\/business\/notifications/] },
  invitations: { methods: ["giveAccess", "resendAccessInvite", "revokeAccessInvite"], paths: [/\/business\/invitations\//, /\/business\/access\/invit/] },
  typed_notes: { methods: ["captureNote"], paths: [] },
  settlement: { methods: [], paths: [/\/business\/open-items/, /\/business\/month-close\/documents/] },
  invoicing: { methods: [], paths: [/\/business\/invoices/, /\/business\/customers/, /\/business\/fiscal-operations/] },
  bank_matching: { methods: [], paths: [/\/business\/bank\//] },
  lifecycle: { methods: [], paths: [/\/business\/owned-spaces/, /\/business\/spaces\/[^/]+\/close/, /ownership-transfers/] },
} as const;

let registeredFetch: typeof globalThis.fetch;
const fetched: string[] = [];
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 1280, height: 900 });
  registeredFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    fetched.push(String(input));
    return Response.json({ code: "not_found" }, { status: 404 });
  };
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => {
  globalThis.fetch = registeredFetch;
  await GlobalRegistrator.unregister();
});

type Switches = Pick<BusinessWorkspaceInfo, "invoicing_available" | "settlement_available" | "typed_notes_available" | "receiving_channels">;
const ALL_OFF: Switches = { invoicing_available: false, settlement_available: false, typed_notes_available: false, receiving_channels: { email: { available: false }, whatsapp: { available: false } } };
const EMAIL_ON: Switches = { ...ALL_OFF, receiving_channels: { email: { available: true }, whatsapp: { available: false } } };

type Mount = {
  /** A failing workspace answer, in place of the one the switches make. */
  workspace?: () => Promise<BusinessWorkspaceInfo>;
  /** A link a phone opens directly, such as `/biz?receipt=<id>`. */
  phoneLink?: string;
  /** The emails the record's original file arrived in, as the API sends them; the sample dossier leaves them out. */
  deliveries?: string[];
  /** The Business the browser kept from the person's last visit. */
  keptGrant?: string;
};

async function mountWorkspace(switches: Switches, { workspace, phoneLink, deliveries, keptGrant }: Mount = {}) {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const spanish = (await import("@/public/locales/es-419/common.json")).default;
  const { BusinessWorkspaceProvider, useBusiness } = await import("@/components/business-app/BusinessWorkspace");
  const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const BusinessPanel = (await import("@/components/business-app/BusinessPanel")).default;
  const BusinessInboxPanel = (await import("@/components/business-app/BusinessInboxPanel")).default;
  const BusinessSidebarNav = (await import("@/components/business-app/BusinessSidebarNav")).default;
  const BusinessBottomTabs = (await import("@/components/business-app/BusinessBottomTabs")).default;
  const { setChosenGrant } = await import("@/lib/business-grant");
  setChosenGrant(keptGrant ?? null);
  const happyDOM = (window as unknown as { happyDOM: { setViewport: (size: { width: number; height: number }) => void } }).happyDOM;
  if (phoneLink) {
    happyDOM.setViewport({ width: 390, height: 844 });
    search = phoneLink.slice(phoneLink.indexOf("?"));
    window.history.replaceState(null, "", phoneLink);
  }
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });

  const fixture = createFixtureBusinessDataSource({ chatAvailable: false });
  const owner = { space_id: "s-own", name: "Ferretería Luna", grant_id: "g-own", role: "owner", business_role: "owner", permissions: ["read", "prepare", "approve", "manage"], capabilities: ["read", "prepare", "approve"] };
  const live = {
    ...fixture,
    mode: "live" as const,
    spaces: async () => [owner],
    spaceDirectory: async () => ({ spaces: [owner], closed_spaces: [], invitations_available: false, can_start_business: true, notifications_available: false }),
    workspace: workspace ?? (async () => ({ ...(await fixture.workspace()), ...switches })),
    dossier: async (id: string) => {
      const found = await fixture.dossier(id);
      if (!deliveries) return found;
      return { ...found, sources: found.sources.map((item) => item.kind === "attachment" && item.connection_id === found.original_connection_id ? { ...item, email_delivery_ids: deliveries } : item) };
    },
  };
  const called: string[] = [];
  const source = new Proxy(live, {
    get(target, key, receiver) {
      const value = Reflect.get(target, key, receiver);
      if (typeof value !== "function") return value;
      return (...args: unknown[]) => { called.push(String(key)); return value.apply(target, args); };
    },
  });

  let api: ReturnType<typeof useBusiness> | null = null;
  const shell = { currentView: "workspace" as const, conversationId: null, isBelowTablet: false, sidebarCollapsed: false, greetingName: null, showWorkspace: () => undefined, newChat: () => undefined, prepareQuestion: () => undefined };
  function Probe() {
    api = useBusiness();
    return <div>
      <BusinessSidebarNav shell={shell} />
      <BusinessBottomTabs shell={shell} />
      <div data-testid="bandeja"><BusinessInboxPanel /></div>
      <div data-testid="panel"><BusinessPanel /></div>
    </div>;
  }
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  const settle = async (done: () => boolean = () => false) => {
    for (let i = 0; i < 60 && !done(); i += 1) await act(async () => { await new Promise((resolve) => setTimeout(resolve, 25)); });
  };
  const bandejaReady = () => host.querySelector('[data-testid="reception-preview"]') !== null && host.querySelector('[data-testid="reception-pending"]') === null && host.querySelector('[data-testid="reception-count-attention"]')?.textContent !== "-";
  const recordReady = () => host.querySelector('[data-testid="receipt-source-channel"]') !== null;
  fetched.length = 0;
  await act(async () => root.render(
    <I18nextProvider i18n={i18n}>
      <BusinessConsentTestProvider accepted>
        <BusinessWorkspaceProvider source={source as never}><Probe /></BusinessWorkspaceProvider>
      </BusinessConsentTestProvider>
    </I18nextProvider>,
  ));
  await settle(phoneLink ? recordReady : bandejaReady);
  return {
    act, called, host, settle, bandejaReady, recordReady,
    api: () => api!,
    unmount: async () => {
      await act(async () => root.unmount());
      host.remove();
      setChosenGrant(null);
      search = "";
      window.history.replaceState(null, "", "/biz");
      happyDOM.setViewport({ width: 1280, height: 900 });
    },
  };
}

function emailRequests(called: readonly string[]) {
  return offRequests(called).filter((request) => request.startsWith("email:"));
}

function offRequests(called: readonly string[]) {
  return Object.entries(OFF_FEATURES).flatMap(([feature, { methods, paths }]) => [
    ...called.filter((method) => (methods as readonly string[]).includes(method)).map((method) => `${feature}: source.${method}()`),
    ...fetched.filter((url) => paths.some((path) => path.test(url))).map((url) => `${feature}: fetch ${url}`),
  ]);
}

test("with every server switch off, the workspace sends no request for an off feature, also after a reload and when the tab returns", async () => {
  const page = await mountWorkspace(ALL_OFF);
  try {
    assert.ok(page.bandejaReady(), "the Bandeja finishes loading with email off");
    assert.ok(page.called.includes("workspace"), "the workspace answer was asked for");
    assert.deepEqual(offRequests(page.called), [], "first load");

    let outcome: string | null = null;
    await page.act(async () => { void page.api().refresh().then((value) => { outcome = value; }); });
    await page.settle(() => outcome !== null);
    assert.equal(outcome, "updated", "a pull to refresh ends with email off");
    assert.ok(page.called.filter((method) => method === "workspace").length >= 2, "the reload asked again");
    assert.deepEqual(offRequests(page.called), [], "after a reload");

    await page.act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      window.dispatchEvent(new Event("focus"));
    });
    await page.settle();
    assert.deepEqual(offRequests(page.called), [], "after the tab returns");

    await page.act(async () => page.api().openPanel({ kind: "email", emailId: "e-linked" }));
    await page.settle(() => page.api().panel.kind === "inbox");
    assert.equal(page.api().panel.kind, "inbox", "a link to an email lands on the Bandeja");
    assert.deepEqual(offRequests(page.called), [], "after a link to an email");
  } finally {
    await page.unmount();
  }
});

test("a close link with Transferir and Cerrar off opens no close screen and asks for nothing about it", async () => {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { default: BusinessApp } = await import("@/components/business-app/BusinessApp");
  const flag = process.env.NEXT_PUBLIC_CUADRAO_BUSINESS_LIFECYCLE_CONTROLS_ENABLED;
  const auth = process.env.NEXT_PUBLIC_MOCK_AUTH;
  delete process.env.NEXT_PUBLIC_CUADRAO_BUSINESS_LIFECYCLE_CONTROLS_ENABLED;
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  const spaceId = "39d12d09-bebe-4992-b6dc-cb1a84d52438";
  window.history.replaceState(null, "", `/biz?lifecycle=close&business=${spaceId}`);
  fetched.length = 0;
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () => root.render(<BusinessApp lifecycle={{ spaceId, action: "close" }} />));
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 100)); });
    assert.deepEqual(offRequests([]), []);
  } finally {
    await act(async () => root.unmount());
    host.remove();
    window.history.replaceState(null, "", "/biz");
    if (flag === undefined) delete process.env.NEXT_PUBLIC_CUADRAO_BUSINESS_LIFECYCLE_CONTROLS_ENABLED;
    else process.env.NEXT_PUBLIC_CUADRAO_BUSINESS_LIFECYCLE_CONTROLS_ENABLED = flag;
    if (auth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
    else process.env.NEXT_PUBLIC_MOCK_AUTH = auth;
  }
});

test("the same workspace asks for received emails once the server turns email receiving on", async () => {
  const page = await mountWorkspace(EMAIL_ON);
  try {
    await page.settle(() => page.called.includes("emailDeliveries"));
    assert.ok(page.called.includes("emailDeliveries"), "the recorder sees an email request when email is on");
  } finally {
    await page.unmount();
  }
});

test("a pull to refresh after the workspace answer failed ends as failed and asks for no email", async () => {
  const failed = async (): Promise<BusinessWorkspaceInfo> => { throw Object.assign(new Error("server"), { status: 500, code: "internal_error" }); };
  const page = await mountWorkspace(EMAIL_ON, { workspace: failed });
  try {
    let outcome: string | null = null;
    await page.act(async () => { void page.api().refresh().then((value) => { outcome = value; }); });
    await page.settle(() => outcome !== null);
    assert.equal(outcome, "failed", "the refresh ends and says it failed");
    assert.deepEqual(emailRequests(page.called), [], "no email request while email availability is unknown");
  } finally {
    await page.unmount();
  }
});

test("a phone that opens a receipt link directly shows See email when the server has email on", async () => {
  const page = await mountWorkspace(EMAIL_ON, { phoneLink: "/biz?receipt=rcpt-listo-imprenta", deliveries: ["email-imprenta"] });
  try {
    assert.ok(page.recordReady(), "the receipt shows where it came from");
    const seeEmail = () => page.host.querySelector('[data-testid="receipt-see-email"]');
    await page.settle(() => seeEmail() !== null);
    assert.equal(seeEmail()?.textContent, "Ver correo");
  } finally {
    await page.unmount();
  }
});

test("a phone that opens a receipt link directly with email off shows no See email and asks for no email", async () => {
  const page = await mountWorkspace(ALL_OFF, { phoneLink: "/biz?receipt=rcpt-listo-imprenta", deliveries: ["email-imprenta"] });
  try {
    assert.ok(page.recordReady(), "the receipt shows where it came from");
    await page.settle();
    assert.ok(page.host.textContent?.includes("Llegó por correo"), "the receipt keeps its email channel");
    assert.ok(page.host.querySelector('[data-testid="receipt-see-email"]') === null);
    assert.deepEqual(emailRequests(page.called), []);
  } finally {
    await page.unmount();
  }
});

/** The server's answer with every fact a record reads from it turned on, so an unknown answer cannot pass for it. */
async function answerWithRecordFeatures(): Promise<BusinessWorkspaceInfo> {
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const answer = await createFixtureBusinessDataSource({ chatAvailable: false, receiptReading: { enabled: true } }).workspace();
  return { ...answer, ...EMAIL_ON, typed_notes_available: true, receipt_limits: { ...answer.receipt_limits, max_bytes: 4_000_000, media_types: ["application/pdf"] } };
}

test("a phone that opens a receipt link directly gives every reader the one workspace answer", async () => {
  const { workspaceReading } = await import("@/components/business-app/ReceiptReadingControl");
  const page = await mountWorkspace(ALL_OFF, { phoneLink: "/biz?receipt=rcpt-listo-imprenta", deliveries: ["email-imprenta"], workspace: answerWithRecordFeatures });
  try {
    await page.settle(() => page.host.querySelector('[data-testid="receipt-see-email"]') !== null);
    const { records, receivingChannels } = page.api();
    assert.equal(receivingChannels.email.available, true, "the email link");
    assert.equal(records.workspace?.typed_notes_available, true, "the typed-note items");
    assert.deepEqual(records.workspace?.receipt_limits, (await answerWithRecordFeatures()).receipt_limits, "both receipt policies come from that answer");
    assert.equal(workspaceReading(records)?.enabled, true, "the reading control");
    const more = [...page.host.querySelectorAll('[data-testid="receipt-more"] [role="menuitem"]')].map((item) => item.textContent);
    assert.ok(more.includes("Agregar nota"), `the record offers the note the server turned on; it offers ${JSON.stringify(more)}`);
    assert.equal(page.called.filter((method) => method === "workspace").length, 1, "one request answers them all");
  } finally {
    await page.unmount();
  }
});

test("leaving a record opened from its link waits for the lists before the Bandeja opens", async () => {
  let asked = 0;
  let answerLists: () => void = () => undefined;
  const workspace = async () => {
    asked += 1;
    if (asked > 1) await new Promise<void>((resolve) => { answerLists = resolve; });
    return answerWithRecordFeatures();
  };
  const page = await mountWorkspace(ALL_OFF, { phoneLink: "/biz?receipt=rcpt-listo-imprenta", keptGrant: "g-own", workspace });
  try {
    await page.settle(() => page.api().records.workspace !== null);
    await page.act(async () => page.api().openPanel({ kind: "inbox" }));
    await page.settle(() => asked > 1 && page.api().chosen !== null);
    assert.equal(page.api().chosen?.grant_id, "g-own", "the Business is known");
    assert.equal(page.api().records.workspace?.typed_notes_available, true, "the record's workspace answer is still held");
    assert.equal(page.api().inboxReady, false, "the workspace answer alone does not open the Bandeja");
    await page.act(async () => answerLists());
    await page.settle(() => page.api().inboxReady === true);
    assert.equal(page.api().inboxReady, true, "the lists' answer opens it");
  } finally {
    await page.unmount();
  }
});
