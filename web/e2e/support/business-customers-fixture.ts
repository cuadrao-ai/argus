import type { Page, Route } from "@playwright/test";
import type { CustomerWrite, ListedCustomer } from "../../lib/business-invoices-api";
import { installReceiptBusiness } from "./business-receipt-fixture";

const blank = { email: "", phone: "", tax_id: "", address: "", notes: "" };
// The invoice client reads ids strictly, and the shared fixture's are plain names.
const BUSINESS_ID = "60000000-0000-4000-8000-000000000001";
const GRANT_ID = "70000000-0000-4000-8000-000000000001";
const PEOPLE = [
  { ...blank, name: "Colmado Aurora", email: "aurora@example.test", phone: "809 555 0100", tax_id: "131793891" },
  { ...blank, name: "Distribuidora de Productos Agropecuarios y Ferreteros del Cibao Central y Asociados, S. R. L.", email: "administracion.y.contabilidad@cibao.example.test" },
  { ...blank, name: "Estudio Palma" },
];

/** Clientes on the connected screen, every API call answered in the page. `refuse` answers a save with the server's field reasons. */
export async function openCustomers(page: Page, { theme = "light", empty = false, refuse }: { theme?: "light" | "dark"; empty?: boolean; refuse?: Record<string, string> } = {}) {
  const at = "2026-10-01T12:00:00Z";
  const id = (n: number) => `50000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
  let records: ListedCustomer[] = empty ? [] : PEOPLE.map((data, index) => ({ id: id(index), business_id: BUSINESS_ID, version: 1, data, archived: false, created_at: at, updated_at: at, last_invoice: index ? null : { number: "E320000000044", issued_on: "2026-10-04" } }));
  await installReceiptBusiness(page, (parts, route: Route, source) => {
    const request = route.request();
    if (parts.join("/") === "workspace") return source.workspace().then(workspace => ({ ...workspace, invoicing_available: true }));
    if (parts[0] === "spaces") return source.spaces().then(([business]) => ({ spaces: [{ ...business, space_id: BUSINESS_ID, grant_id: GRANT_ID }] }));
    if (parts[0] === "invoices" && request.method() === "GET") return Promise.resolve({ items: [], total: 0, page: 1, page_size: 25, stage_counts: {}, summaries: [], query_version: "v1", issuance_available: false });
    if (parts.join("/") === "profile-details/check") {
      const digits = (request.postDataJSON() as { phone: string }).phone.replace(/\D/g, "");
      if (digits.length === 10) return Promise.resolve({ phone: `+1 ${digits.slice(0, 3)} ${digits.slice(3, 6)} ${digits.slice(6)}` });
      return route.fulfill({ status: 422, json: { code: "invalid_business_profile", context: { field_errors: { phone: "invalid_business_phone_length" } } } }).then(() => null);
    }
    if (parts[0] !== "customers") return;
    return (async () => {
      if (request.method() === "GET") {
        const archived = new URL(request.url()).searchParams.get("archived") === "true";
        const items = records.filter(record => record.archived === archived);
        return { items, total: items.length, page: 1, page_size: 25 };
      }
      if (refuse) { await route.fulfill({ status: 422, json: { type: "https://api.argus.app/problems/customer-invalid", title: "customer_invalid", status: 422, detail: "customer_invalid", code: "customer_invalid", request_id: "customers-fixture", context: { field_errors: refuse } } }); return null; }
      const { data, archived } = request.postDataJSON() as CustomerWrite;
      const index = records.findIndex(record => record.id === parts[1]);
      const saved = index < 0
        ? { id: id(records.length), business_id: BUSINESS_ID, version: 1, data, archived, created_at: at, updated_at: at, last_invoice: null }
        : { ...records[index], version: records[index].version + 1, data, archived };
      records = index < 0 ? [...records, saved] : records.with(index, saved);
      return saved;
    })();
  }, theme);
  await page.goto("/biz?view=invoicing");
  await page.getByText("Clientes", { exact: true }).first().click();
  await page.getByRole("button", { name: "Agregar cliente", exact: true }).waitFor();
}
