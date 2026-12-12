import assert from "node:assert/strict";
import type { ReactNode } from "react";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import spanish from "@/public/locales/es-419/common.json";
import type { BusinessContextValue } from "@/components/business-app/BusinessWorkspace";

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 1440, height: 900 });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => { await GlobalRegistrator.unregister(); });
let cleanup = async () => {};
afterEach(async () => { await cleanup(); (await import("@/components/layout/overlayStack")).resetOverlayStack(); document.body.innerHTML = ""; });

const feed = spanish.business.activity_feed;
const activityWords = {
  date: spanish.business.review.date, people: feed.filters.person, areas: feed.cols.area, actions: spanish.business.search.badge_action,
  clear: spanish.business.transactions.layout.clear, remove: (label: string) => `${feed.filters.remove} ${label}`,
  dates: { all: feed.filters.all, today: spanish.business.history.today, week: feed.filters.week, month: spanish.business.period.last_30_days },
};
const business = { receivingChannels: { email: { available: true }, whatsapp: { available: true } }, records: { workspace: { typed_notes_available: false } } } as unknown as BusinessContextValue;

type Screen = { sections: (width: number) => string[]; pick: { section: string; label: string; cleared: string | null }; render: () => Promise<ReactNode> };
const screens: Record<"Registros" | "Bandeja" | "Actividad", Screen> = {
  Registros: {
    sections: () => ["Adjunto", "Monto", "Emisor", "Tipo de gasto"],
    pick: { section: "Adjunto", label: "Sin documento", cleared: "Cualquiera" },
    render: async () => {
      const Filters = (await import("@/components/business-app/transacciones/RecordsFiltersPreview")).default;
      const { emptyPreviewFilters } = await import("@/components/business-app/transacciones/records-filter-preview-model");
      return <Filters controls={null} searchClear={null} options={null} family="purchase" value={emptyPreviewFilters("DOP")} onChange={() => undefined} />;
    },
  },
  Bandeja: {
    sections: () => ["Canal", "Enviado por"],
    pick: { section: "Canal", label: "Carga web", cleared: null },
    render: async () => {
      const Filters = (await import("@/components/business-app/recepcion/ReceptionFilters")).default;
      const { emptyReceptionFilters } = await import("@/components/business-app/recepcion/reception-filters");
      const { BusinessContext } = await import("@/components/business-app/business-context");
      return <BusinessContext.Provider value={business}><Filters value={emptyReceptionFilters()} onChange={() => undefined} senders={[{ id: "a", name: "Ana Peña" }]} /></BusinessContext.Provider>;
    },
  },
  Actividad: {
    sections: (width) => [...(width < 768 ? [activityWords.date] : []), activityWords.people, activityWords.areas, activityWords.actions],
    pick: { section: activityWords.people, label: "Ana Peña", cleared: null },
    render: async () => {
      const { default: Filters, EMPTY_ACTIVITY_FILTERS } = await import("@/components/business-app/actividad/ActivityFilters");
      const options = { people: [{ value: "Ana Peña", label: "Ana Peña" }], areas: [{ value: "records", label: spanish.business.nav.transactions }], actions: [{ value: "files", label: spanish.business.email.files }] };
      return <Filters value={EMPTY_ACTIVITY_FILTERS} onChange={() => undefined} options={options} words={activityWords} datePicker={null} />;
    },
  },
};

async function open(screen: Screen, width: number) {
  (window as unknown as { happyDOM: { setViewport: (size: { width: number; height: number }) => void } }).happyDOM.setViewport({ width, height: 844 });
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const i18n = (await import("i18next")).default.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
  const host = document.createElement("div"); document.body.append(host); const root = createRoot(host);
  const element = await screen.render();
  await act(async () => root.render(<I18nextProvider i18n={i18n}>{element}</I18nextProvider>));
  cleanup = async () => { await act(async () => root.unmount()); host.remove(); };
  const click = (node: Element | null | undefined) => act(async () => { assert.ok(node); (node as HTMLElement).click(); });
  await click([...host.querySelectorAll('button[aria-haspopup="dialog"]')].find(node => node.textContent?.startsWith("Filtros")));
  const panelButtons = () => [...document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button')];
  return {
    click,
    sections: () => [...document.querySelectorAll("[data-group]")].map(node => node.textContent?.replaceAll("•", "")),
    clearAll: () => panelButtons().find(node => node.textContent === "Limpiar filtros")!,
    sectionClears: () => panelButtons().filter(node => node.textContent === "Limpiar"),
    choice: (text: string) => [...document.querySelectorAll("label")].find(node => node.textContent === text)?.querySelector("input"),
    section: (text: string) => [...document.querySelectorAll("[data-group]")].find(node => node.textContent?.replaceAll("•", "") === text),
  };
}

for (const [name, screen] of Object.entries(screens)) for (const width of [1440, 390]) {
  test(`${name} at ${width}px shows exactly its own sections and no per-section Limpiar`, async () => {
    const panel = await open(screen, width);
    assert.deepEqual(panel.sections(), screen.sections(width));
    for (const section of screen.sections(width)) {
      if (width < 1024 && !panel.section(section)) await panel.click([...document.querySelectorAll("[role=dialog] button")].find(node => node.textContent === spanish.business.transactions.layout.filters.back));
      await panel.click(panel.section(section));
      assert.deepEqual(panel.sectionClears().map(node => node.textContent), [], section);
    }
  });

  test(`${name} at ${width}px greys out Limpiar filtros until a pick, then clears the draft`, async () => {
    const panel = await open(screen, width);
    assert.equal(panel.clearAll().disabled, true, "nothing selected");
    await panel.click(panel.section(screen.pick.section));
    await panel.click(panel.choice(screen.pick.label));
    assert.equal(panel.choice(screen.pick.label)?.checked, true);
    assert.equal(panel.clearAll().disabled, false, "a pick enables it");
    await panel.click(panel.clearAll());
    assert.equal(panel.choice(screen.pick.label)?.checked, false, "the pick is cleared");
    if (screen.pick.cleared) assert.equal(panel.choice(screen.pick.cleared)?.checked, true);
    assert.equal(panel.clearAll().disabled, true, "nothing selected again");
  });
}

for (const width of [1440, 390]) test(`Registros at ${width}px keeps an inverted amount range unappliable and clearable`, async () => {
  const panel = await open(screens.Registros, width);
  await panel.click(panel.section("Monto"));
  const { act } = await import("react");
  const fields = [...document.querySelectorAll<HTMLInputElement>('input[inputmode="decimal"]')];
  for (const [index, value] of ["500", "100"].entries()) await act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(fields[index], value); fields[index].dispatchEvent(new Event("input", { bubbles: true })); });
  assert.equal(document.querySelector('[role="alert"]')?.textContent, spanish.business.transactions.layout.filters.amount.invalid);
  assert.equal([...document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button')].find(node => node.textContent === "Aplicar")!.disabled, true);
  assert.equal(panel.clearAll().disabled, false);
  await panel.click(panel.clearAll());
  assert.equal(panel.clearAll().disabled, true);
  assert.ok([...document.querySelectorAll<HTMLInputElement>('input[inputmode="decimal"]')].every(input => input.value === ""));
  assert.ok(document.querySelector('[role="alert"]') === null, "the range error is gone");
});

for (const [name, reserved] of [["Registros", 320], ["Bandeja", 405], ["Actividad", 405]] as const) test(`${name} keeps its own ${reserved}px popover above a low toolbar`, async () => {
  const measure = HTMLElement.prototype.getBoundingClientRect;
  HTMLElement.prototype.getBoundingClientRect = function (this: HTMLElement) { return this.getAttribute("aria-haspopup") === "dialog" ? new DOMRect(400, 625, 120, 44) : measure.call(this); };
  try {
    await open(screens[name], 1440);
    const popover = document.querySelector<HTMLElement>('[role="dialog"]')!;
    assert.equal(popover.style.top, `${844 - reserved - 16}px`);
    assert.equal(popover.style.maxHeight, `${reserved}px`);
  } finally { HTMLElement.prototype.getBoundingClientRect = measure; }
});
