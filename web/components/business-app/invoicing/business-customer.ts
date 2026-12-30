import { formatCustomerTaxId } from "./customer-validation";
import type { InvoiceCustomer } from "./invoice-draft";

// A customer of Clientes as the screens hold it. Nothing here comes from the full invoicing shell.
export type BusinessCustomer = InvoiceCustomer & { status: "active" | "archived"; createdAt?: string; updatedAt?: string };

export const blankCustomer = (id: string): BusinessCustomer => ({ id, name: "", email: "", phone: "", taxId: "", address: "", status: "active" });
export function customerSnapshot({ id, name, email, phone, address, taxId }: BusinessCustomer): InvoiceCustomer {
  return { id, name, email, phone, address, taxId: formatCustomerTaxId(taxId) };
}
export function matchesCustomer(customer: BusinessCustomer, query: string): boolean {
  const normalize = (value: string) => value.normalize("NFD").replace(/\p{M}/gu, "").toLocaleLowerCase();
  const wanted = normalize(query.trim()), digits = wanted.replace(/[+() -]/g, "");
  return normalize(`${customer.name} ${customer.email} ${customer.taxId}`).includes(wanted) || /^\d+$/.test(digits) && [customer.phone, customer.taxId].some(value => value.replace(/\D/g, "").includes(digits));
}
