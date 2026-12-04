import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import recorded from "@cuadrao/shared/registros-split-purchases.json";
import { keepOwnListSearch } from "./fixtures/own-list-search";
import { mountConnectedReport as mount, unmountConnectedReport as cleanup } from "./support/business-reports-connected";

await keepOwnListSearch();

const originalMock = process.env.NEXT_PUBLIC_MOCK_AUTH;
beforeAll(() => { process.env.NEXT_PUBLIC_MOCK_AUTH = "true"; GlobalRegistrator.register({ url: "http://localhost/biz", width: 1440, height: 900 }); (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true; });
afterEach(async () => { await cleanup(); (await import("@/components/layout/overlayStack")).resetOverlayStack(); document.body.innerHTML = ""; });
afterAll(async () => { await GlobalRegistrator.unregister(); if (originalMock === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH; else process.env.NEXT_PUBLIC_MOCK_AUTH = originalMock; });

test("Compras lists the purchases and fills its cards after one is accepted with Servicios and Bienes both filled", async () => {
  // The answer the real route gave: a typed Servicios with Bienes as the rest of the net, Bienes alone, and neither side.
  await mount({ queryAnswer: () => recorded.query as never });

  assert.equal(document.querySelectorAll("tbody tr").length, 3);
  assert.match(document.querySelector('[data-testid="records-count"]')!.textContent!, /3/);
  const table = document.querySelector('[data-testid="transacciones-records"]')!.textContent!;
  for (const row of recorded.query.items) assert.ok(table.includes(row.counterparty!), row.counterparty!);
  const cards = document.querySelector('[data-testid="records-overview-preview"]')!.textContent!;
  assert.match(cards, /Bienes\s*DOP\s*1,700\.00/);
  assert.match(cards, /Servicios\s*DOP\s*300\.00/);
  assert.doesNotMatch(document.body.textContent!, /Esta función no está disponible ahora/);
  assert.equal(document.querySelector('[data-overview-filter="fiscal"]')!.querySelector(".font-display")?.textContent, "3");
});
