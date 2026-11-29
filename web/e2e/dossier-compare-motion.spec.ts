import sharp from "sharp";
import { expect, test, type Locator } from "@playwright/test";
import { dossierFixtureIds } from "../components/business-app/dossier-fixtures";
import type { BusinessComparedDocument } from "../lib/business-dossier";
import { installReceiptBusiness } from "./support/business-receipt-fixture";

function receipt(id: string): BusinessComparedDocument {
  const received_at = "2026-11-03T12:00:00Z";
  return {
    draft_id: id, state: "open", received_at, approved_at: null,
    counterparty: "Comercio de prueba", occurred_on: "2026-11-03",
    amount: "100.00", currency: "DOP", fiscal_number: null,
    file: { connection_id: id, filename: id + ".png", media_type: "image/png", preview_media_type: "image/jpeg", channel: "web", received_at },
  };
}

function trackPreview(frame: Locator) {
  return frame.evaluateHandle(element => {
    const heights = new Set<number>();
    const fades = new Set<number>();
    let request: number;
    function sample() {
      heights.add(element.getBoundingClientRect().height);
      for (const animation of element.getAnimations({ subtree: true })) {
        const effect = animation.effect as KeyframeEffect;
        if (effect.target?.querySelector("img") && effect.getKeyframes().some(frame => frame.opacity !== undefined)) {
          fades.add(Number(effect.getTiming().duration));
        }
      }
      request = requestAnimationFrame(sample);
    }
    sample();
    return () => {
      cancelAnimationFrame(request);
      return { heights: [...heights], fades: [...fades] };
    };
  });
}

for (const width of [390, 1440]) for (const motion of ["no-preference", "reduce"] as const) {
  test(`Comparar keeps the current image until the saved image loads at ${width}px with ${motion} motion`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: 1000 });
    await page.emulateMedia({ reducedMotion: motion });
    const current = receipt("actual");
    const saved = receipt("anterior");
    let release!: () => void;
    const held = new Promise<void>(resolve => { release = resolve; });
    await installReceiptBusiness(page, ([resource, id, action], route, source) => {
      if (resource === "drafts" && action === "dossier") return source.dossier(dossierFixtureIds.ready).then(base => ({
        ...base, draft_id: current.draft_id, sources: [], listo_gaps: ["duplicate"],
        bandeja_group: { group: "attention", reason: "duplicate", label: "needs_attention" },
        duplicate_candidates: [{
          draft_id: saved.draft_id, version: 1, basis: "read_facts", decisions: [],
          comparison: { document: current, other: saved, differences: ["file"], recommendation: null },
        }],
      }));
      if (resource === "receipts" && action === "preview") {
        const body = `<svg xmlns="http://www.w3.org/2000/svg" width="${id === "actual" ? 320 : 440}" height="440"><rect width="100%" height="100%" fill="white"/><text x="24" y="56" font-size="24">Recibo ${id}</text></svg>`;
        return (id === saved.draft_id ? held : Promise.resolve()).then(async () => route.fulfill({ body: await sharp(Buffer.from(body)).png().toBuffer(), contentType: "image/png" })).then(() => null);
      }
    });

    await page.goto("/biz?draft=actual");
    await page.getByTestId("dossier-reason").click();
    const source = page.getByTestId("receipt-review-source");
    const image = source.locator("img").first();
    await expect.poll(() => image.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(320);
    await page.getByRole("radio", { name: "Guardado antes" }).scrollIntoViewIfNeeded();
    const original = await image.getAttribute("src");
    const frame = await source.boundingBox();
    expect(frame!.height).toBeGreaterThan(0);
    const sample = await trackPreview(source);
    const requested = page.waitForRequest(request => request.url().endsWith("/receipts/anterior/preview"));
    await page.getByRole("radio", { name: "Guardado antes" }).click();
    await requested;
    try {
      await expect(source.getByRole("status")).toHaveText(/.+/);
      await expect(source.locator("[data-receipt-download]")).toHaveCount(0);
      await page.screenshot({ path: testInfo.outputPath("compare-waiting.png") });
      expect(await page.locator("img").evaluateAll((images, src) => images.some(img =>
        img.getAttribute("src") === src && img.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })), original)).toBe(true);
    } finally { release(); }
    const next = source.locator("img").filter({ visible: true }).last();
    await expect.poll(() => next.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(440);
    const visibleWidths = () => source.locator("img").evaluateAll(images => images
      .filter(img => img.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }))
      .map(img => img.naturalWidth));
    await expect.poll(visibleWidths).toEqual([440]);
    await page.getByRole("radio", { name: "Este", exact: true }).click();
    await expect.poll(visibleWidths).toEqual([320]);
    const { heights, fades } = await sample.evaluate(finish => finish());
    expect(heights).toEqual([frame!.height]);
    expect(await source.boundingBox()).toMatchObject({ width: frame!.width, height: frame!.height });
    if (motion === "reduce") expect(fades).toEqual([]);
    else expect(fades).toContain(200);
  });
}
