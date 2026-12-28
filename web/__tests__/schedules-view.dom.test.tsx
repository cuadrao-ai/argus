import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { InvoiceSchedule } from "@/components/business-app/invoicing/schedule-preview-model";
import { keepOwnListSearch } from "./fixtures/own-list-search";
import { translate } from "./support/i18n-instance";

await keepOwnListSearch();
let cleanup = async () => {};
beforeAll(() => { GlobalRegistrator.register({ url: "http://localhost/biz" }); (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true; });
afterEach(async () => { await cleanup(); cleanup = async () => {}; document.body.innerHTML = ""; });
afterAll(async () => { await GlobalRegistrator.unregister(); });

async function mount(statuses: InvoiceSchedule["status"][]) {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const { default: SchedulesView } = await import("@/components/business-app/invoicing/SchedulesView");
  const { invoicePreviewSeed } = await import("@/components/business-app/invoicing/invoice-preview-model");
  const [template] = invoicePreviewSeed("seeded", "Correction");
  const schedules = statuses.map((status, index): InvoiceSchedule => ({ id: String(index), name: `Servicio ${index}`, customerId: "none", template, anchorDate: "2026-12-01", frequency: "monthly", mode: "draft", status }));
  const i18n = await translate("es-419");
  const host = document.createElement("div"); document.body.append(host);
  const root = createRoot(host);
  await act(async () => root.render(<I18nextProvider i18n={i18n}><SchedulesView schedules={schedules} customers={[]} panelOpen={false} onCreate={() => undefined} onSelect={() => undefined} onStatus={() => undefined} /></I18nextProvider>));
  cleanup = async () => { await act(async () => root.unmount()); };
  return {
    pause: () => act(async () => [...document.querySelectorAll<HTMLElement>("[role=radio]")].find(node => node.textContent?.startsWith("Pausadas"))!.click()),
    search: (value: string) => act(async () => { const input = document.querySelector<HTMLInputElement>('input[type="search"]')!; Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value); input.dispatchEvent(new Event("input", { bubbles: true })); }),
  };
}
const createButtons = () => [...document.querySelectorAll("button")].filter(node => node.textContent?.trim() === "Crear programación").map(node => node.closest("h3 ~ *, [data-compact]") ? "empty state" : "toolbar");

const STATES: [string, InvoiceSchedule["status"][], ((page: Awaited<ReturnType<typeof mount>>) => Promise<void>) | null, string][] = [
  ["no schedules yet", [], null, "empty state"],
  ["no schedules, looking at Pausadas", [], page => page.pause(), "toolbar"],
  ["no schedules, with a search", [], page => page.search("luz"), "toolbar"],
  ["some active", ["active", "paused"], null, "toolbar"],
  ["all paused", ["paused"], null, "toolbar"],
  ["none paused", ["active"], page => page.pause(), "toolbar"],
  ["a search with no matches", ["active"], page => page.search("luz"), "toolbar"],
];
for (const [name, statuses, go, place] of STATES) test(`Programadas has one create button: ${name}`, async () => {
  const page = await mount(statuses); await go?.(page);
  assert.deepEqual(createButtons(), [place]);
});
