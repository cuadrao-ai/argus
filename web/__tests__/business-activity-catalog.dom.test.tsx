import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { afterAll, afterEach, beforeAll, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessContextValue } from "@/components/business-app/BusinessWorkspace";
import spanish from "@/public/locales/es-419/common.json";
import { translate } from "./support/i18n-instance";

const copy = spanish.business.activity_feed;
const words = {
  areas: { ...copy.areas, records: spanish.business.nav.transactions, business: spanish.business.nav.label },
  groups: { ...copy.groups, files: spanish.business.email.files },
  filters: { ...copy.filters, action: spanish.business.search.badge_action, area: spanish.business.activity_feed.cols.area, clear: spanish.business.transactions.layout.clear },
};
const openapi = readFileSync(new URL("../../docs/api/openapi.yaml", import.meta.url), "utf8");
const itemSchema = openapi.match(/^    ActivityItem:\n(?: {5,}.*\n)+/m);
assert.ok(itemSchema, "the published activity item");
const actions: string[] = Bun.YAML.parse(itemSchema[0]).ActivityItem.properties.action.enum;
const areas = ["records", "documents", "business"] as const;
const groups = ["files", "reviews", "approvals", "settings"] as const;

// Vary the response independently of the action, so a web-side lookup cannot pass.
const items = [...actions, "untranslated_action"].map((action, i) => ({
  count: action === "create_receipt_documents" ? 3 : null,
  id: String(i), occurred_at: "2026-11-25T10:00:00Z", action,
  actor: { kind: "member", shown_as: "name", display_name: i === 0 ? "Paola Díaz" : i === 1 ? "Ana Peña" : `[row ${i}]`, photo_url: i === 0 ? "https://example.test/paola.webp" : null },
  object: null, area: areas[i % areas.length], group: groups[i % groups.length],
  restricted: i % 2 === 0,
}));

const withoutPhotos = items.map(item => ({ ...item, actor: { ...item.actor, photo_url: null } }));
let liveItems = withoutPhotos;
let waitForPage: Promise<void> | undefined;
const pageSchema = openapi.match(/^    ActivityPage:\n(?: {5,}.*\n)+/m);
assert.ok(pageSchema, "the published activity page");
const facets = Bun.YAML.parse(pageSchema[0]).ActivityPage.properties;
const facetValues = { areas: facets.areas.items.enum as string[], action_groups: facets.action_groups.items.enum as string[] };
let activityReads = 0;
mock.module("@/lib/business-activity-api", () => ({
  getBusinessActivity: async () => { activityReads++; await waitForPage; return { items: liveItems, next_cursor: null, ...facetValues }; },
}));
mock.module("@/components/business-app/actividad/activity-sample", () => ({
  fixtureItems: () => withoutPhotos,
}));

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz?view=activity", width: 1440 });
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
});
const originalFetch = globalThis.fetch;
let cleanup = async () => {};
afterEach(async () => {
  await cleanup();
  globalThis.fetch = originalFetch;
  liveItems = withoutPhotos;
  activityReads = 0;
  waitForPage = undefined;
});
afterAll(async () => { await GlobalRegistrator.unregister(); });

async function mount(mode: "live" | "fixture") {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const { default: ActivityDraft } = await import("@/components/business-app/actividad/ActivityDraft");
  const context = { source: { mode }, chosen: { space_id: "sample" }, openPanel: () => {} } as unknown as BusinessContextValue;
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const i18n = await translate("es-419");
  cleanup = async () => { await act(async () => root.unmount()); host.remove(); };
  await act(async () => root.render(
    <I18nextProvider i18n={i18n}><BusinessContext.Provider value={context}><ActivityDraft /></BusinessContext.Provider></I18nextProvider>,
  ));
  return {
    act,
    rows: () => [...host.querySelectorAll('[data-surface-block="history"] li')],
    click: async (selector: string, label: string) => {
      const control = [...document.querySelectorAll<HTMLElement>(selector)].find(node => node.textContent === label);
      assert.ok(control, label);
      await act(async () => control.click());
    },
  };
}

test("every feed action uses the supplied area and managers-only mark", async () => {
  const page = await mount("live");
  assert.ok(document.querySelector('[data-list-filter-toolbar]') !== null, "Actividad uses the shared toolbar");
  const rows = page.rows();
  assert.equal(rows.length, items.length);
  items.forEach((item, i) => {
    const row = rows[i];
    assert.ok(row.textContent.includes(item.actor.display_name));
    assert.ok(row.textContent.includes(words.areas[item.area]), item.action);
    assert.equal(!!row.querySelector(`[aria-label="${copy.managers_only}"]`), item.restricted, item.action);
  });
  for (const [action, expected] of Object.entries({
    create_receipt_documents: "convirtió un documento en 3",
    add_part: "agregó una parte a un documento", join_parts: "unió dos partes en un documento", separate_parts: "separó las partes de un documento",
    invoice_setup_saved: "guardó los datos de facturación", invoice_certificate_saved: "subió el certificado digital", invoice_range_added: "agregó una secuencia de comprobantes",
    invoice_sent: "envió una factura a la DGII", invoice_accepted: "emitió una factura",
  })) {
    const index = items.findIndex(item => item.action === action);
    assert.ok(index >= 0 && rows[index].textContent.includes(expected), action);
  }
  assert.ok(rows.at(-1)?.textContent.includes(copy.actions.other));
});

test("every server area and action group facet has a localized picker label", async () => {
  const page = await mount("live");
  await page.click("button", spanish.business.transactions.layout.filters.title);
  for (const [field, label] of [["areas", words.filters.area], ["action_groups", words.filters.action]] as const) {
    await page.click('[role="tab"]', label);
    const options = [...document.querySelectorAll('[role="tabpanel"] label')]
      .slice(1).map(option => option.textContent?.trim());
    assert.equal(options.length, facetValues[field].length);
    assert.equal(options.every(option => !!option && !option.startsWith("business.")), true);
    assert.equal(new Set(options).size, options.length);
  }
});

test("sample date controls do not filter rows or request an activity page", async () => {
  const page = await mount("fixture");
  const before = page.rows().map(row => row.textContent);
  assert.ok(before.length > 0);
  await page.click(`button[aria-label="${spanish.business.review.date}: ${copy.filters.all}"]`, copy.filters.all);
  await page.click("button", spanish.business.history.today);
  assert.equal(document.querySelector(`button[aria-label="${spanish.business.review.date}: ${copy.filters.all}"]`)?.textContent, copy.filters.all);
  assert.deepEqual(page.rows().map(row => row.textContent), before);
  await page.click("button", spanish.business.transactions.layout.filters.title);
  for (const label of [copy.filters.person, words.filters.area, words.filters.action]) {
    await page.click('[role="tab"]', label);
    const options = [...document.querySelectorAll<HTMLInputElement>('[role="tabpanel"] input[type="checkbox"]')];
    assert.deepEqual(options.map(option => option.disabled), [true]);
  }
  assert.equal(activityReads, 0);
});

test("Actividad downloads signed photos as inline images and refreshes after a person save", async () => {
  const { profileAppearanceChanged } = await import("@/lib/account-profile");
  liveItems = items;
  const signed = items[0].actor.photo_url;
  const downloads: Array<[string, RequestCredentials | undefined]> = [];
  globalThis.fetch = async (url, options) => {
    assert.equal(String(url), signed);
    downloads.push([String(url), options?.credentials]);
    return new Response("pixels", { headers: { "Content-Type": "image/webp" } });
  };
  const page = await mount("live");
  await page.act(async () => { await new Promise(resolve => setTimeout(resolve, 25)); });
  const [withPhoto, withoutPhoto] = page.rows();
  assert.match(withPhoto.querySelector('img[alt=""]')?.getAttribute("src") ?? "", /^data:image\/webp;base64,/);
  assert.equal(withoutPhoto.querySelector('img[alt=""]')?.getAttribute("src"), undefined);
  assert.equal(withoutPhoto.querySelector('[data-avatar="initials"]')?.textContent, "AP");
  assert.equal(downloads.length > 0 && downloads.every(([, credentials]) => credentials === "omit"), true);
  assert.equal(activityReads, 1);

  liveItems = items.map((item, i) => i === 0 ? { ...item, actor: { ...item.actor, photo_url: null } } : item);
  await page.act(async () => { window.dispatchEvent(new Event(profileAppearanceChanged)); });
  assert.equal(activityReads, 2);
  assert.equal(page.rows()[0]?.querySelector('img[alt=""]')?.getAttribute("src") ?? null, null);
  assert.equal(page.rows()[0]?.querySelector('[data-avatar="initials"]')?.textContent, "PD");
});

test("Actividad keeps the last rows while applying or clearing a filter, then replaces them", async () => {
  const page = await mount("live");
  const original = page.rows().map(row => row.textContent);
  assert.ok(original.length > 1);
  const filtered = Promise.withResolvers<void>();
  waitForPage = filtered.promise;
  await page.click(`button[aria-label="${spanish.business.review.date}: ${copy.filters.all}"]`, copy.filters.all);
  await page.click("button", spanish.business.history.today);
  assert.deepEqual(page.rows().map(row => row.textContent), original, "show the last rows until the request settles");
  liveItems = withoutPhotos.slice(1, 2);
  await page.act(async () => filtered.resolve());
  const expected = page.rows().map(row => row.textContent);
  assert.equal(expected.length, 1);
  const cleared = Promise.withResolvers<void>();
  waitForPage = cleared.promise;
  await page.click(`button[aria-label="${spanish.business.review.date}: ${spanish.business.history.today}"]`, spanish.business.history.today);
  await page.click("button", copy.filters.all);
  assert.deepEqual(page.rows().map(row => row.textContent), expected, "clearing a filter also waits for the new answer");
  liveItems = withoutPhotos;
  await page.act(async () => cleared.resolve());
  assert.deepEqual(page.rows().map(row => row.textContent), original);
});
