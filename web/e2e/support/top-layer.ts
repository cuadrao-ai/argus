import { expect, type Locator } from "@playwright/test";

export async function expectTopLayer(layer: Locator) {
  await expect(layer).toBeVisible();
  await expect.poll(() => layer.evaluate((element) => {
    const r = element.getBoundingClientRect();
    const inset = Math.min(12, r.width / 4, r.height / 4);
    const points = [
      [(r.left + r.right) / 2, (r.top + r.bottom) / 2],
      [r.left + inset, r.top + inset], [r.right - inset, r.top + inset],
      [r.left + inset, r.bottom - inset], [r.right - inset, r.bottom - inset],
    ];
    return {
      fits: r.left >= -1 && r.top >= -1 && r.right <= innerWidth + 1 && r.bottom <= innerHeight + 1,
      hits: points.map(([x, y]) => element.contains(document.elementFromPoint(x, y))),
    };
  }), { message: "the whole layer fits and takes the pointer" }).toEqual({ fits: true, hits: [true, true, true, true, true] });
}
