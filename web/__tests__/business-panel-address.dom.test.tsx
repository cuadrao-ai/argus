import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessContextValue, BusinessPanelState } from "@/components/business-app/BusinessWorkspace";
import type { ChatShellBridge } from "@/components/chat/ChatWorkspace";
import type { GrantedSpace } from "@/lib/business-api";
import spanish from "@/public/locales/es-419/common.json";
import { createBusinessReportHttpFixture } from "./fixtures/business-report-http-fixture";
import { installRouter, Router, useRouterSearch } from "./support/step-router";

mock.module("next/navigation", () => ({
  useSearchParams: useRouterSearch,
  useRouter: () => ({ push() {}, replace() {} }),
  usePathname: () => "/biz",
}));

const original = { fetch: globalThis.fetch, mockAuth: process.env.NEXT_PUBLIC_MOCK_AUTH };
let close = async () => {};
beforeAll(async () => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 1440, height: 900 });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  installRouter((await import("react-dom")).flushSync);
});
afterEach(async () => { await close(); globalThis.fetch = original.fetch; });
afterAll(async () => {
  if (original.mockAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
  else process.env.NEXT_PUBLIC_MOCK_AUTH = original.mockAuth;
  await GlobalRegistrator.unregister();
});

const A = { space_id: "9b0c3d2e-5a41-4f6e-8d7c-1a2b3c4d5e6f", grant_id: "1c2d3e4f-5a6b-4c7d-8e9f-0a1b2c3d4e5f", name: "Colmado Uno", role: "owner", capabilities: ["read", "prepare", "approve"], permissions: ["read", "prepare", "approve", "manage", "download", "export"], access_seen: true } satisfies GrantedSpace;
const B: GrantedSpace = { ...A, space_id: "39d12d09-bebe-4992-b6dc-cb1a84d52438", grant_id: "af2d018e-6e6c-4fc7-9602-9b0b31ff9bc0", name: "Taller Dos" };

async function mount(start: string, width = 1440) {
  (window as unknown as { happyDOM: { setViewport: (size: { width: number; height: number }) => void } }).happyDOM.setViewport({ width, height: 900 });
  // The entry a person arrived from, so Back has somewhere to go and a step too many shows.
  window.history.replaceState(null, "", "/before");
  window.history.pushState(null, "", start);
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18n = (await import("i18next")).default.createInstance();
  const { I18nextProvider } = await import("react-i18next");
  const { BusinessWorkspaceProvider, useBusiness } = await import("@/components/business-app/BusinessWorkspace");
  const { default: BusinessPanel } = await import("@/components/business-app/BusinessPanel");
  const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
  const { useChatWorkspace } = await import("@/components/chat/ChatWorkspace");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const { default: CenteredDialog } = await import("@/components/ui/CenteredDialog");
  const { resetOverlayEntries } = await import("@/lib/overlay-history");
  const { setChosenGrant } = await import("@/lib/business-grant");
  const { ShellAccount } = await import("./support/shell-account");
  const { useEffect, useState } = await import("react");
  resetOverlayEntries();
  setChosenGrant(A.grant_id);
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } } });
  const reports = createBusinessReportHttpFixture();
  reports.controls.bandejaCount = 3;
  const requests: string[] = [];
  globalThis.fetch = (async (input, init) => {
    requests.push(new URL(String(input)).pathname);
    return /\/(reports\/|report-views)/.test(String(input)) ? reports.request(input, init) : Response.json({}, { status: 404 });
  }) as typeof fetch;
  const fixture = createFixtureBusinessDataSource();
  const source = {
    ...fixture, mode: "live" as const,
    spaceDirectory: async () => ({ spaces: [A, B], closed_spaces: [] }),
    workspace: async () => ({ ...await fixture.workspace(), records_default_currency: "DOP" }),
  };
  let context!: BusinessContextValue;
  let openDialog!: (step: (() => void) | null) => void;
  const shell = { currentView: "workspace", memberId: "actor", isBelowTablet: width < 720, showWorkspace() {}, newChat() {}, prepareQuestion() {} } as unknown as ChatShellBridge;
  function Screen() {
    context = useBusiness();
    const workspace = useChatWorkspace();
    const [step, setStep] = useState<{ run: () => void } | null>(null);
    openDialog = (run) => setStep(run && { run });
    useEffect(() => { workspace?.onShellChange?.(shell); }, []); // eslint-disable-line react-hooks/exhaustive-deps
    return <main>
      <ShellAccount member="actor" dismissed={[]}><BusinessPanel /></ShellAccount>
      {step ? <CenteredDialog title="Prueba" closeLabel="Cerrar" onClose={() => setStep(null)}><button type="button" data-testid="step" onClick={() => { setStep(null); step.run(); }} /></CenteredDialog> : null}
    </main>;
  }
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const wait = (ms: number) => act(async () => { await new Promise(resolve => setTimeout(resolve, ms)); });
  close = async () => { await act(async () => root.unmount()); await wait(20); host.remove(); setChosenGrant(null); };
  await act(async () => root.render(<I18nextProvider i18n={i18n}><BusinessConsentTestProvider accepted><Router><BusinessWorkspaceProvider source={source as never}><Screen /></BusinessWorkspaceProvider></Router></BusinessConsentTestProvider></I18nextProvider>));
  const settle = async (done: () => boolean) => {
    for (let i = 0; i < 100 && !done(); i++) await wait(10);
    assert.ok(done(), `${document.body.textContent?.slice(-600)}`);
  };
  await settle(() => context.chosen !== null && context.records.workspace !== null);
  const click = async (element: Element | null | undefined) => { assert.ok(element); await act(async () => (element as HTMLElement).click()); await wait(30); };
  return {
    act, click, settle, wait, requests,
    context: () => context,
    param: (name: string) => new URLSearchParams(window.location.search).get(name),
    step: async (delta: number) => { await act(async () => { window.history.go(delta); }); await wait(30); },
    fromDialog: async (run: () => void) => { await act(async () => openDialog(run)); await click(document.querySelector('[data-testid="step"]')); },
    openDialog: async () => { await act(async () => openDialog(() => {})); await wait(10); },
  };
}

type Page = Awaited<ReturnType<typeof mount>>;
const dialog = () => document.querySelector('[role="dialog"]');
/** Every part of the address; their order says nothing. */
const listed = () => [...new URLSearchParams(window.location.search)].map(String).sort();
const button = (label: string) => [...document.querySelectorAll("button")].find(node => node.textContent?.trim() === label);

async function openExport(page: Page) {
  const exporter = () => document.querySelector<HTMLButtonElement>('[data-testid="records-export"]');
  await page.settle(() => exporter()?.disabled === false);
  await page.click(exporter());
  await page.settle(() => !!button("Ver en Bandeja"));
}

for (const width of [1440, 390]) {
  test(`Ver en Bandeja names the Bandeja in the address, one Back from Registros, at ${width}px`, async () => {
    const page = await mount("/biz?view=transactions", width);
    await openExport(page);
    const registros = listed();
    await page.click(button("Ver en Bandeja"));
    assert.equal(page.context().panel.kind, "inbox");
    assert.equal(page.param("view"), "inbox", "a reload lands on the Bandeja");
    assert.ok(dialog() === null);

    await page.step(-1);
    assert.equal(page.context().panel.kind, "transactions");
    assert.deepEqual(listed(), registros, "Registros comes back on the same list");
    await page.settle(() => document.querySelector<HTMLButtonElement>('[data-testid="records-export"]')?.disabled === false);
    assert.ok(dialog() === null, "the export dialog stays closed");

    await page.step(1);
    assert.equal(page.context().panel.kind, "inbox");
    assert.equal(page.param("view"), "inbox");
  });
}

const closers: Record<string, (page: Page) => Promise<void>> = {
  "the X": page => page.click(dialog()?.querySelector(`button[aria-label="${spanish.common.close}"]`)),
  "Escape": async page => { await page.act(async () => { document.activeElement?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true })); }); await page.wait(30); },
  "a click outside": page => page.click(document.querySelector("button.absolute.inset-0")),
  "Back": page => page.step(-1),
};
for (const [name, dismiss] of Object.entries(closers)) {
  test(`closing the export dialog with ${name} leaves Registros and its one history step`, async () => {
    const page = await mount("/biz?view=transactions");
    await openExport(page);
    const registros = listed();
    await dismiss(page);
    assert.ok(dialog() === null);
    assert.equal(page.context().panel.kind, "transactions");
    assert.deepEqual(listed(), registros);
    await page.step(-1);
    assert.equal(window.location.pathname, "/before", "the dialog left no step of its own");
  });
}

const inbox: BusinessPanelState = { kind: "inbox" };
const steps: Record<string, { run: (context: BusinessContextValue) => void; view: string | null }> = {
  "opens a screen": { run: context => context.openPanel(inbox), view: "inbox" },
  "opens a settings tab": { run: context => context.openPanel({ kind: "business", tab: "equipo" }), view: "business" },
  "switches Business": { run: context => context.chooseBusiness(B.grant_id), view: null },
};
for (const [name, { run, view }] of Object.entries(steps)) {
  test(`a dialog that ${name} leaves that screen's address in place of the record it covered`, async () => {
    const page = await mount("/biz?receipt=rcpt-ferreteria", 390);
    await page.fromDialog(() => run(page.context()));
    assert.ok(dialog() === null);
    assert.equal(page.param("view"), view);
    assert.equal(page.param("receipt"), null, "a reload does not open the old record");
    await page.step(-1);
    assert.equal(window.location.pathname, "/before");
  });
}

test("a screen opened from search is one Back from the screen it was searched on", async () => {
  const page = await mount("/biz?view=activity");
  await page.fromDialog(() => page.context().openPanel(inbox, { keepsBack: true }));
  assert.equal(page.param("view"), "inbox");
  await page.step(-1);
  assert.equal(page.context().panel.kind, "activity");
  assert.equal(page.param("view"), "activity");
});

test("Back closes an open dialog and keeps a screen that changed behind it", async () => {
  const page = await mount("/biz?view=activity");
  await page.openDialog();
  await page.act(async () => page.context().openPanel(inbox));
  await page.step(-1);
  assert.ok(dialog() === null);
  assert.equal(page.context().panel.kind, "inbox");
  assert.equal(page.param("view"), "inbox");
});

test("Back asks a screen with unsaved changes first, and its address stays until it lets go", async () => {
  const page = await mount("/biz?view=activity");
  await page.fromDialog(() => page.context().openPanel(inbox, { keepsBack: true }));
  let proceed: (() => void) | undefined;
  const release = page.context().guardPanel((_next, go) => { proceed = go; });
  await page.step(-1);
  assert.equal(page.context().panel.kind, "inbox");
  assert.equal(page.param("view"), "inbox");
  release();
  await page.act(async () => proceed!());
  assert.equal(page.context().panel.kind, "activity");
  assert.equal(page.param("view"), "activity");
});

test("Back from a record opened after a Registros step returns to the list as it stood before the step", async () => {
  const page = await mount("/biz?view=transactions");
  const header = () => [...document.querySelectorAll("th")].find(node => node.textContent?.includes(spanish.business.transactions.columns.fecha));
  await page.settle(() => !!header()?.querySelector("button"));
  const list = listed();
  await page.click(header()!.querySelector("button"));
  assert.notDeepEqual(listed(), list);
  await page.act(async () => page.context().openPanel({ kind: "receipt", receiptId: "rcpt-ferreteria", list: "transactions" }));
  await page.wait(30);
  await page.step(-1);
  assert.equal(page.context().panel.kind, "transactions");
  assert.deepEqual(listed(), list);
});
