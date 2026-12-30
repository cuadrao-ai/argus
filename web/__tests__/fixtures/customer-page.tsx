import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll } from "bun:test";
import type { ReactNode } from "react";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessContextValue, PanelGuard } from "@/components/business-app/BusinessWorkspace";
import type { InvoiceWorkspaceTransport } from "@/components/business-app/invoicing/ConnectedInvoicingWorkspace";
import type { CustomerInput, CustomerWrite, InvoiceQuery, InvoiceWrite, ListedCustomer } from "@/lib/business-invoices-api";
import { getChosenGrant, setChosenGrant } from "@/lib/business-grant";
import { removeSessionStored } from "@/lib/browser-storage";
import { invoiceScope, savedCustomer, savedInvoice } from "./business-invoice-fixture";
import { keepOwnListSearch } from "./own-list-search";
import { translate, type TestLanguage } from "../support/i18n-instance";

/** Clientes is one set of components on two screens: the sample and the one connected to the server. */
export const SCREENS = ["sample", "connected"] as const;
type Screen = typeof SCREENS[number];

let cleanup = async () => {};
export const unmount = async () => { await cleanup(); cleanup = async () => {}; };

export async function registerCustomerPage() {
  await keepOwnListSearch();
  const chosenGrant = getChosenGrant();
  beforeAll(() => { GlobalRegistrator.register({ url: "http://localhost/biz?view=invoicing&invoicePreview=seeded" }); Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true }); });
  afterEach(async () => {
    await unmount();
    (await import("@/components/layout/overlayStack")).resetOverlayStack();
    (await import("@/components/business-app/foundation/toasts")).clearToasts();
    document.body.innerHTML = ""; setChosenGrant(chosenGrant); removeSessionStored("cuadrao:invoice_commands:v2");
  });
  afterAll(async () => { await GlobalRegistrator.unregister(); });
}

export const customer = (n: number, data: Partial<CustomerInput> = {}, last_invoice: ListedCustomer["last_invoice"] = null): ListedCustomer => ({ ...savedCustomer(), id: `50000000-0000-4000-8000-${String(n).padStart(12, "0")}`, data: { ...savedCustomer().data, name: `Cliente ${n}`, ...data }, last_invoice });

type PhoneAnswer = { phone: string } | { refused: string };
/** The server's part of Clientes: it keeps what it is sent, tax ids as digits. */
export function fakeServer(records: ListedCustomer[] = [customer(1), customer(2)]) {
  const writes: { id: string | null; key: string; body: CustomerWrite }[] = [], drafts: InvoiceWrite[] = [];
  const reads: string[] = [], phones: string[] = [], asked: Pick<InvoiceQuery, "search" | "archived">[] = [];
  const server = {
    writes, drafts, reads, phones, asked, records,
    refuse: null as null | (() => Error),
    /** Set to hold every save until it is called. */
    held: null as null | Promise<void>,
    phone: (typed: string): PhoneAnswer | Promise<PhoneAnswer> => ({ phone: typed }),
    transport: {
      listCustomers: async (_scope, query) => {
        reads.push("customers"); asked.push({ search: query.search, archived: query.archived });
        const items = records.filter(record => record.archived === Boolean(query.archived) && record.data.name.toLowerCase().includes((query.search ?? "").toLowerCase()));
        return { items: structuredClone(items), total: items.length, page: 1, page_size: 25 };
      },
      listInvoices: async () => ({ items: [], total: 0, page: 1, page_size: 25, stage_counts: {}, summaries: [], query_version: "v1", issuance_available: false }),
      getCustomer: async (_scope, id) => { reads.push(id); return structuredClone(records.find(record => record.id === id)!); },
      checkCustomerPhone: async typed => { phones.push(typed); return server.phone(typed); },
      saveCustomer: async (_scope, id, key, body) => {
        writes.push({ id, key, body: structuredClone(body) });
        await server.held;
        const refusal = server.refuse?.(); if (refusal) throw refusal;
        const at = records.findIndex(record => record.id === id);
        const data = { ...body.data, tax_id: body.data.tax_id.replaceAll("-", "") };
        const record = at < 0 ? customer(records.length + 1, data) : { ...records[at], version: records[at].version + 1, data, archived: body.archived };
        if (at < 0) records.push(record); else records[at] = record;
        return structuredClone(record);
      },
      saveInvoice: async (_scope, _id, _key, body) => { drafts.push(structuredClone(body)); return savedInvoice(body.data); },
      previewAmounts: () => new Promise(() => {}),
      getInvoiceIssuer: () => new Promise(() => {}),
    } as Partial<InvoiceWorkspaceTransport> as InvoiceWorkspaceTransport,
  };
  return server;
}

type Options = { width?: number; server?: ReturnType<typeof fakeServer>; prepare?: boolean; language?: TestLanguage };
export async function mount(screen: Screen, { width = 1440, server = fakeServer(), prepare = true, language = "es-419" }: Options = {}) {
  (window as unknown as { happyDOM: { setWindowSize: (size: { width: number; height: number }) => void } }).happyDOM.setWindowSize({ width, height: 900 });
  const { act, useContext } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const { ReportToastWorkspace, ToastBoundary } = await import("@/components/business-app/foundation/ToastViewport");
  const { default: InvoicingPreview } = await import("@/components/business-app/invoicing/InvoicingPreview");
  const { default: Connected } = await import("@/components/business-app/invoicing/ConnectedInvoicingWorkspace");
  const i18n = await translate(language);
  setChosenGrant(invoiceScope.grantId);
  let guard: PanelGuard | null = null;
  const context = { chosen: { space_id: crypto.randomUUID(), name: "Negocio de muestra" }, panel: { kind: "invoicing" }, openPanel: () => undefined, guardPanel: (next: PanelGuard) => { guard = next; return () => { guard = null; }; } } as unknown as BusinessContextValue;
  const view: ReactNode = screen === "sample" ? <InvoicingPreview currency="DOP" /> : <Connected scope={invoiceScope} business="Negocio de muestra" capabilities={{ prepare, download: true }} currency="DOP" transport={server.transport} />;
  const Workspace = ({ children }: { children: ReactNode }) => <section ref={useContext(ReportToastWorkspace)}>{children}</section>;
  const host = document.createElement("div"); document.body.append(host);
  const root = createRoot(host);
  await act(async () => { root.render(<I18nextProvider i18n={i18n}><BusinessContext.Provider value={context}><ToastBoundary><Workspace>{view}</Workspace></ToastBoundary></BusinessContext.Provider></I18nextProvider>); });
  cleanup = async () => { await act(async () => root.unmount()); host.remove(); };
  /** Lets every answer that is already on its way reach the screen. */
  const settle = async () => { for (let turn = 0; turn < 3; turn += 1) await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)); }); };
  const press = async (node: HTMLElement | null | undefined, name: string) => { assert.ok(node, `missing ${name}`); await act(async () => node.click()); await settle(); };
  const shownText = (node: HTMLElement) => { const copy = node.cloneNode(true) as HTMLElement; copy.querySelectorAll('[aria-hidden="true"]').forEach(part => part.remove()); return copy.textContent?.trim() ?? ""; };
  const buttonsIn = (place: ParentNode | null) => [...place?.querySelectorAll<HTMLButtonElement>("button") ?? []].filter(node => !node.closest("[hidden]"));
  const button = (text: string, place: ParentNode | null = document) => buttonsIn(place).find(node => shownText(node) === text);
  /** A field of the customer form by its name, the list's own search, or any field by its id. */
  const field = (key: string) => document.querySelector<HTMLInputElement>(key === "search" ? '[data-testid="customers-view"] input[type="search"]' : `#${key.includes("-") ? key : `customer-${key}`}`);
  const typed = (key: string) => { const input = field(key); assert.ok(input, `missing field ${key}`); return input; };
  const tray = () => document.querySelector<HTMLElement>('[data-testid="customer-dossier"]')?.closest<HTMLElement>('[role="region"], [role="dialog"]') ?? null;
  const rows = () => [...document.querySelectorAll<HTMLElement>('[data-testid="customers-view"] tbody tr')];
  const question = () => document.querySelector<HTMLElement>('[role="alertdialog"]');
  const page = {
    server, act, settle, press, button, field, tray, rows, question,
    guard: () => guard,
    click: (text: string, place?: ParentNode | null) => press(button(text, place), text),
    type: (key: string, value: string) => { const input = typed(key); return act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value); input.dispatchEvent(new Event("input", { bubbles: true })); }); },
    /** The person goes from a field to `to`, or to no control at all. */
    leaveFor: async (key: string, to: HTMLElement | null = null) => { const input = typed(key); await act(async () => { input.dispatchEvent(new FocusEvent("focusout", { bubbles: true, relatedTarget: to })); }); await settle(); },
    errorOf: (key: string) => typed(key).ownerDocument.querySelector(`#${typed(key).id}-note`)?.textContent || undefined,
    labels: (place: ParentNode | null) => [...place?.querySelectorAll("label") ?? []].map(node => node.textContent),
    openRow: (index = 0) => press(rows()[index]?.querySelector("button"), `row ${index}`),
    openCard: () => press(document.querySelector<HTMLElement>("button[data-row]"), "the first row of a phone"),
    closePanel: () => press([...document.querySelectorAll<HTMLButtonElement>('button[aria-label="Cerrar"]')].filter(node => node.querySelector("svg") && !node.closest('[hidden], [data-testid="toast"]')).at(-1), "Cerrar"),
    openMore: () => press(document.querySelector<HTMLElement>('[data-testid="customer-more"] button'), "Más"),
    /** The pills at the foot of the open customer, from left to right. */
    footer: () => buttonsIn(tray()).filter(node => node.closest("[data-footer-slot]")).map(node => shownText(node) || node.getAttribute("aria-label")),
    facts: () => [...tray()?.querySelectorAll("dl > div") ?? []].map(node => [node.querySelector("dt")?.textContent, node.querySelector("dd")?.textContent]),
    notices: () => [...document.querySelectorAll<HTMLElement>('[data-testid="toast"]')].map(node => node.querySelector("p")?.textContent),
    noticeAction: (text: string) => press(button(text, document.querySelector('[data-testid="toast"]')), text),
    tab: (name: string) => press([...document.querySelectorAll<HTMLElement>('[role="tab"]')].find(node => node.textContent === name), name),
    tabs: () => [...document.querySelectorAll<HTMLElement>('[data-testid="customers-view"] [role="tab"]')].map(node => [node.textContent, node.getAttribute("aria-selected")]),
    headings: () => [...document.querySelectorAll('[data-testid="customers-view"] thead th')].map(node => node.textContent),
    names: () => rows().map(row => row.querySelector("strong")?.textContent),
  };
  await page.click(language === "en" ? "Customers" : "Clientes");
  return page;
}
export type CustomerPage = Awaited<ReturnType<typeof mount>>;
