import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act } from "react";
import { reportRequestSchema } from "@/lib/business-reports-api";
import { keepOwnListSearch } from "./fixtures/own-list-search";
import { mountAnnotatedReport as mount, unmountConnectedReport } from "./support/business-reports-connected";

await keepOwnListSearch();
const originalMock = process.env.NEXT_PUBLIC_MOCK_AUTH;
beforeAll(() => {
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 1440, height: 900 });
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
});
afterEach(async () => {
  await unmountConnectedReport();
  document.body.innerHTML = "";
});
afterAll(async () => {
  await GlobalRegistrator.unregister();
  if (originalMock === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
  else process.env.NEXT_PUBLIC_MOCK_AUTH = originalMock;
});

test("live Registros keeps rows through fast typing and rejects the late report", async () => {
  const initial = reportRequestSchema.parse({ schema_version: 2, filters: { record_families: ["sale"] } });
  const releases = new Map<string, () => void>();
  const page = await mount({ initial, queryAnswer: async (request, answer) => {
    if (request.filters.q) await new Promise<void>(resolve => releases.set(request.filters.q, resolve));
    return answer;
  } });
  const fixtureFetch = globalThis.fetch;
  const signals = new Map<string, AbortSignal>();
  globalThis.fetch = (input, init) => {
    if (String(input).endsWith("/reports/query") && init?.signal) {
      signals.set(reportRequestSchema.parse(JSON.parse(String(init.body))).filters.q, init.signal);
    }
    return fixtureFetch(input, init);
  };
  const type = (query: string) => page.type(document.querySelector<HTMLInputElement>('input[type="search"]')!, query);
  const queries = () => page.fixture.calls.filter(call => call.path.endsWith("/reports/query")).map(call => reportRequestSchema.parse(call.body).filters.q);
  const rendered = () => document.querySelector('[data-testid="transacciones-records"]')?.textContent;
  const initialRows = rendered();
  assert.equal(document.querySelectorAll("tbody tr").length, 25);
  try {
    await type("prov");
    await type("proveedor");
    assert.deepEqual(queries(), [""]);
    assert.equal(rendered(), initialRows);
    await page.settle(() => releases.has("proveedor"));
    assert.deepEqual(queries(), ["", "proveedor"]);
    assert.equal(rendered(), initialRows);

    await type("jose pena");
    assert.equal(signals.get("proveedor")?.aborted, true);
    await page.settle(() => releases.has("jose pena"));
    await act(async () => releases.get("jose pena")!());
    await page.settle(() => document.querySelector('[data-testid="records-count"]')?.textContent?.includes("1 de 1") ?? false);
    assert.match(rendered()!, /José Peña/);
    await act(async () => releases.get("proveedor")!());
    assert.match(rendered()!, /José Peña/);
    assert.doesNotMatch(rendered()!, /Proveedor/);

    await type("");
    await page.settle(() => document.querySelectorAll("tbody tr").length === 25);
    assert.deepEqual(queries(), ["", "proveedor", "jose pena", ""]);
  } finally {
    await act(async () => releases.forEach(release => release()));
  }
});

test("a failed Registros search drops the old rows and keeps the existing retry", async () => {
  const page = await mount({ initial: reportRequestSchema.parse({ schema_version: 2, filters: { record_families: ["sale"] } }) });
  page.fixture.controls.reportUnavailable = true;
  const search = document.querySelector<HTMLInputElement>('input[type="search"]')!;
  await page.type(search, "pena");
  assert.equal(document.querySelectorAll("tbody tr").length, 25);
  await page.settle(() => page.button("Reintentar") !== undefined);
  assert.equal(document.querySelector('[data-testid="transacciones-records"]') === null, true);
  page.fixture.controls.reportUnavailable = false;
  await page.click(page.button("Reintentar"));
  await page.settle(() => document.querySelector('[data-testid="records-count"]')?.textContent?.includes("1 de 1") ?? false);
  assert.match(document.querySelector('[data-testid="transacciones-records"]')?.textContent ?? "", /José Peña/);
});

test("Registros keeps the existing empty-search message until the next answer lands", async () => {
  let release = () => {};
  const gate = new Promise<void>(resolve => { release = resolve; });
  const initial = reportRequestSchema.parse({ schema_version: 2, filters: { record_families: ["sale"] } });
  const page = await mount({ initial, queryAnswer: async (request, answer) => {
    if (request.filters.q === "pena") await gate;
    return answer;
  } });
  const search = document.querySelector<HTMLInputElement>('input[type="search"]')!;
  const emptyTitle = () => document.querySelector('[data-empty-kind="no_results"] h3')?.textContent;
  try {
    await page.type(search, "comercio inexistente");
    await page.settle(() => emptyTitle() === "No hay resultados para esta búsqueda");
    await page.type(search, "pena");
    assert.equal(emptyTitle(), "No hay resultados para esta búsqueda");
  } finally { await act(async () => release()); }
});
