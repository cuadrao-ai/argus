import type { TFunction } from "i18next";
import details from "@cuadrao/shared/business-details-limits.json";
import filerTaxId from "@cuadrao/shared/filer-tax-id.json";
import limits from "@cuadrao/shared/invoice-text-limits.json";
import { emailAddressValid } from "@/lib/email-address";
import { formatRnc } from "@/lib/rnc-status";
import type { InvoiceCustomer } from "./invoice-preview-model";

const ALL_ZEROS = new RegExp(`^(?:${filerTaxId.all_zeros})$`);

/** Which Dominican id a value is, dashes and spaces aside; null for anything else. */
export function domesticTaxIdKind(value: string): "rnc" | "cedula" | null {
  const digits = value.replace(/[ -]/g, "");
  if (!/^[0-9]+$/.test(digits) || ALL_ZEROS.test(digits)) return null;
  return digits.length === filerTaxId.digits.rnc ? "rnc" : digits.length === filerTaxId.digits.cedula ? "cedula" : null;
}

export function formatCustomerTaxId(value: string): string {
  return domesticTaxIdKind(value) ? formatRnc(value) : value;
}

/** A customer's number as a person reads it, with its kind: «RNC 1-31-79389-1». */
export function taxIdText(t: TFunction, value: string): string {
  const kind = domesticTaxIdKind(value);
  return kind ? `${t(`business.dgii.tax_id_${kind}`)} ${formatCustomerTaxId(value)}` : value;
}

/** The name that the server gives to a customer's field inside an invoice. */
export const customerPath = (key: string) => `customer_input.${key === "taxId" ? "tax_id" : key}`;

/** How many letters a text has, as the server counts them. */
export const letters = (text: string) => Array.from(text).length;
/** The server's reason for a text that a send has no room for, or null when it fits. */
export const tooLong = (text: string, most: number) => letters(text) > most ? `provider_max_${most}` : null;

/** What is missing or wrong in a customer, with the server's own reasons. `invoice-ready-cases.json` is the table that both run. */
export function customerErrors(customer: Omit<InvoiceCustomer, "id">, requireDomesticTaxId = false): Record<string, string> {
  const errors: Record<string, string> = {};
  const name = tooLong(customer.name, limits.customer.name_sent) ?? (customer.name.trim() ? null : "required");
  if (name) errors.name = name;
  const email = customer.email.trim();
  if (email && !emailAddressValid(email)) errors.email = "email";
  const taxId = customer.taxId.trim();
  if (taxId ? !domesticTaxIdKind(taxId) : requireDomesticTaxId) errors.taxId = taxId ? "tax_id" : "required";
  // An invoice prints the address of its customer in the room that a Business has for its own.
  const address = tooLong(customer.address, details.address);
  if (address) errors.address = address;
  return errors;
}

/** The words for one error of a customer or an invoice, whichever side found it. */
export function invoicingErrorText(t: TFunction, code: string): string {
  const most = /^provider_max_(\d+)$/.exec(code)?.[1];
  if (most) return t("business.settings.profile_error_length", { count: Number(most) });
  if (code === "phone_region") return t("business.settings.profile_error_phone_region");
  if (code === "invalid") return t("business.invoicing.invalid");
  return t([`business.invoicing_preview.error_${code === "phone_empty" ? "phone_length" : code}`, "business.invoicing.invalid"]);
}
