import assert from "node:assert/strict";
import { describe, test } from "bun:test";
import type { BusinessFact } from "@/lib/business-dossier";
import { registerReceiptReviewPage, setup, type Dossier } from "./fixtures/receipt-review-page";

registerReceiptReviewPage();

/** A purchase as the server sends it for one number: the number, the type it names, and whether the 606 lists it. */
const numbered = (number: string, type: string | null, keptOff = false) => (dossier: Dossier) => {
  const fiscal = dossier.facts.fiscal!;
  const held: BusinessFact<string> = { state: "known", value: number, origin: "extracted", verified: false, source_ids: [] };
  const none: BusinessFact<string> = { state: "unknown", value: null, origin: null, verified: false, source_ids: [] };
  dossier.facts.fiscal = number.startsWith("E") ? { ...fiscal, ecf: held, ncf: none } : { ...fiscal, ncf: held, ecf: none };
  dossier.comprobante_type = type;
  dossier.kept_off_606 = keptOff;
};

type Page = Awaited<ReturnType<typeof setup>>;
const typeRow = (page: Page) => page.host.querySelector<HTMLElement>('[data-testid="receipt-comprobante-type"]');
const valueOf = (row: HTMLElement | null) => row?.querySelector("[data-row-value]")?.textContent ?? null;
const labelOf = (row: HTMLElement | null) => row?.querySelector("[data-row-label]")?.textContent ?? null;
const generalCard = (page: Page) => page.host.querySelector('[data-testid="receipt-facts-choices"]');
const fiscalCard = (page: Page) => page.host.querySelector('[data-testid="fiscal-declaration"] [data-group="identity"]');

describe("Tipo de comprobante in the Comprobante card", () => {
  test("an E31 purchase reads its code and label under the e-CF, read-only, and keeps both Reporte 606 cards", async () => {
    const page = await setup("fiscal", numbered("E310000012345", "E31"));
    try {
      const row = typeRow(page);
      assert.ok(labelOf(row) === "Tipo de comprobante", `label: ${labelOf(row)}`);
      assert.ok(valueOf(row) === "E31 · Crédito fiscal", `value: ${valueOf(row)}`);
      assert.ok(row?.previousElementSibling?.getAttribute("data-fact") === "fiscal_number", "the row sits right under the number");
      assert.ok(row?.querySelector("button") === null, "nobody edits the type: it follows the number");
      assert.ok(row?.querySelector('[data-testid^="row-status-"]') === null, "a clean type has nothing in its status slot");
      assert.ok(generalCard(page) !== null, "General keeps the Reporte 606 card");
      assert.ok(fiscalCard(page)?.querySelector("h3")?.textContent === "Reporte 606", "Datos fiscales keeps the Reporte 606 card");
    } finally { await page.close(); }
  });

  for (const [number, type, words] of [["E320000012345", "E32", "E32 · Consumo"], ["B0200000412", "B02", "B02 · Consumo"]] as const) {
    test(`a ${type} purchase reads «${words}» and shows no Reporte 606 card on General or Datos fiscales`, async () => {
      const page = await setup("fiscal", numbered(number, type, true));
      try {
        assert.ok(valueOf(typeRow(page)) === words, `value: ${valueOf(typeRow(page))}`);
        assert.ok(generalCard(page) === null, "General hides the Reporte 606 card");
        assert.ok(fiscalCard(page) === null, "Datos fiscales hides the Reporte 606 card");
        assert.ok(page.host.querySelector('[data-testid="fiscal-declaration"] [data-group="amounts"]') !== null, "the rest of Datos fiscales stays");
      } finally { await page.close(); }
    });
  }

  test("a number that names no type DGII defines shows no row", async () => {
    const page = await setup("fiscal", numbered("B010000041", null));
    try {
      assert.ok(typeRow(page) === null, "no type, no row");
      assert.ok(page.host.querySelector('[data-fact="fiscal_number"]') !== null, "the number row stays");
      assert.ok(generalCard(page) !== null, "the Reporte 606 card stays");
    } finally { await page.close(); }
  });

  test("a sale reads its own code and label", async () => {
    const page = await setup("fiscal", (dossier) => { numbered("B0200000412", "B02")(dossier); dossier.document_type = "venta"; });
    try {
      assert.ok(valueOf(typeRow(page)) === "B02 · Consumo", `value: ${valueOf(typeRow(page))}`);
    } finally { await page.close(); }
  });
});
