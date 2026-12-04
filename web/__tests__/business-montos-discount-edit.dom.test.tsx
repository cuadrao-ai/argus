import assert from "node:assert/strict";
import { test } from "bun:test";
import { fill, landed, registerReceiptReviewPage, setup } from "./fixtures/receipt-review-page";

registerReceiptReviewPage();

test("Descuento is corrected in place like Propina legal, and the write goes through Montos", async () => {
  const montos: unknown[] = [];
  const page = await setup("fiscal", (dossier) => {
    if (dossier.facts.discount?.state !== "known") dossier.facts.discount = { state: "known", value: "190.00", origin: "extracted", verified: false, source_ids: [] };
  }, (fixture) => ({
    reviewMontos: async (draft, version, review, key) => { montos.push(review); return fixture.reviewMontos!(draft, version, review, key); },
  }));
  try {
    assert.equal(page.row("discount").querySelector("[data-row-value]")?.textContent, "-190.00");
    await page.openRow("discount");
    await fill(page, '[data-testid="dossier-review-discount"]', "100.00");
    await page.check("discount");
    await page.wait(() => page.row("discount").querySelector("[data-row-value]")?.textContent === "-100.00");
    assert.ok(landed(page.row("discount")));
    assert.deepEqual(montos, [{ discount: { state: "known", value: "100.00" } }]);
    assert.deepEqual(page.writes, []);
  } finally { await page.close(); }
});
