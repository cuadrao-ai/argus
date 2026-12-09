import { expect, test } from "@playwright/test";
import { join } from "node:path";
import { atMidMonth, installReceiptBusiness } from "./support/business-receipt-fixture";

for (const width of [1440, 390]) test.describe(`Eliminados at ${width}px`, () => {
  test.use({ viewport: { width, height: width === 390 ? 844 : 900 }, hasTouch: width === 390 });

  for (const theme of ["light", "dark"] as const) test(`Ver keeps its position without Restaurar in ${theme}`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce", colorScheme: theme });
    await atMidMonth(page);
    await installReceiptBusiness(page, (parts, route, source) => {
      if (parts[0] !== "receipts" || parts.length !== 1) return undefined;
      return source.receiptPage!("all").then(({ items, activity }) => ({
        activity: { ...activity, bandeja_eliminados_count: 2 },
        items: new URL(route.request().url()).searchParams.get("view") !== "all" ? [] :
          ["Materiales de oficina", "Factura de transporte"].map((title, index) => ({
            ...items[index], title, status: "dismissed", delete_available: false, restore_available: index === 0,
            bandeja_group: { ...items[index].bandeja_group, group: "eliminados" },
            deleted: {
              actor: { actor_id: "30000000-0000-4000-8000-000000000001", display_name: "Ana Peña", shown_as: "name" },
              at: "2026-10-19T15:00:00Z", purge_at: "2026-10-26T15:00:00Z", key: `delete-${index}`,
              previous_state: { state: "accepted", group: null },
            },
          })),
      }));
    }, theme);
    await page.goto("/biz?view=inbox");
    await page.getByRole("tab", { name: /Eliminados/ }).click();
    const rows = page.getByTestId("deleted-document-row");
    await expect(rows).toHaveCount(2);
    expect(await rows.getByRole("button", { name: "Restaurar", exact: true }).count()).toBe(1);
    expect(await rows.getByTestId("purge-document").count()).toBe(1);
    const viewButtons = rows.getByRole("button", { name: "Ver", exact: true });
    await expect(viewButtons).toHaveCount(2);
    const [firstX, secondX] = await viewButtons.evaluateAll(buttons => buttons.map(button => button.getBoundingClientRect().x));
    expect(firstX).toBe(secondX);
    if (process.env.EVIDENCE_DIR) {
      await viewButtons.last().scrollIntoViewIfNeeded();
      if (width === 1440) await rows.filter({ has: page.getByTestId("purge-document") }).hover();
      await expect(viewButtons.first()).toBeInViewport();
      await expect(viewButtons.last()).toBeInViewport();
      await page.screenshot({ path: join(process.env.EVIDENCE_DIR, `eliminados-${width}-${theme}.png`), animations: "disabled", style: "nextjs-portal { display: none }" });
    }
  });
});
