import { expect, test } from "@playwright/test";
import { bandejaRows, installReceiptBusiness, reviewAction } from "./support/business-receipt-fixture";

const FILE = "Colmado Viaje.jpg";

test("a signed-in owner uploads a receipt, accepts it, and finds it in Registros", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await installReceiptBusiness(page);
  await page.goto("/biz?view=inbox");
  await expect(page.getByTestId("workspace-panel-region")).toBeVisible();

  await page.getByTestId("business-primary-upload").click();
  const dialog = page.getByRole("dialog", { name: "Agregar documentos", exact: true });
  await dialog.locator('input[type="file"]').first().setInputFiles({
    name: FILE,
    mimeType: "image/jpeg",
    buffer: Buffer.from("synthetic fixture"),
  });
  await expect(dialog.getByRole("button", { name: "Revisar 1 documento", exact: true })).toBeEnabled({ timeout: 15_000 });
  await dialog.getByRole("button", { name: "Cerrar", exact: true }).click();

  const row = bandejaRows(page).getByTestId("reception-row").filter({ hasText: FILE });
  await expect(row).toBeVisible();
  await reviewAction(page, /Colmado Viaje/).click();
  await expect(page.getByTestId("business-record-review")).toBeVisible();
  await expect(page.locator("#receipt-review-title")).toHaveText(FILE);

  await page.getByTestId("receipt-review-footer").getByRole("button", { name: /^Aceptar(?: (?:Ctrl ↵|⌘↵))?$/ }).click();
  await page.getByTestId("business-sidebar-nav").getByRole("button", { name: "Registros", exact: true }).click();
  await expect(page).toHaveURL(/view=transactions/);
  await expect(page.getByRole("grid", { name: "Registros" })).toContainText(FILE);
});
