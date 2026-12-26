import type { Page } from "@playwright/test";
import { invoicePage, invoiceScope, sentInvoice } from "../../__tests__/fixtures/business-invoice-fixture";
import { openCustomers } from "./business-customers-fixture";
import { installReceiptBusiness } from "./business-receipt-fixture";

/** One issued invoice, open on the connected screen, every API call answered in the page. */
export async function openIssuedInvoice(page: Page, { theme }: { theme: "light" | "dark" }) {
  const invoice = sentInvoice("accepted");
  await installReceiptBusiness(page, (parts, _route, source) => {
    const path = parts.join("/");
    if (path === "workspace") return source.workspace().then(workspace => ({ ...workspace, invoicing_available: true }));
    if (path === "spaces") return source.spaces().then(([business]) => ({ spaces: [{ ...business, space_id: invoiceScope.businessId, grant_id: invoiceScope.grantId }] }));
    if (path === "invoices") return Promise.resolve(invoicePage([invoice]));
    if (path === `invoices/${invoice.id}`) return Promise.resolve(invoice);
  }, theme);
  await page.goto("/biz?view=invoicing");
  await page.getByTestId("invoices-view").locator("[data-row]").filter({ visible: true }).click();
}

/** Crear factura at its first step, with the customers of Clientes. */
export async function openNewInvoice(page: Page, { theme }: { theme: "light" | "dark" }) {
  await openCustomers(page, { theme });
  await page.getByText("Facturas", { exact: true }).first().click();
  await page.getByRole("button", { name: "Crear factura", exact: true }).filter({ visible: true }).click();
}
