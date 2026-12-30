import type { TFunction } from "i18next";
import filerTaxId from "@cuadrao/shared/filer-tax-id.json";
import { customerInputLimits } from "@/lib/business-invoices-api";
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

export function customerErrors(customer: Omit<InvoiceCustomer, "id">, requireDomesticTaxId = false): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!customer.name.trim()) errors.name = "required";
  else if (customer.name.length > customerInputLimits.name) errors.name = "name_length";
  const email = customer.email.trim();
  if (email && !emailAddressValid(email)) errors.email = "email";
  const taxId = customer.taxId.trim();
  if (requireDomesticTaxId && !taxId) errors.taxId = "required";
  else if (requireDomesticTaxId || /^[0-9 -]+$/.test(taxId)) {
    if (!domesticTaxIdKind(taxId)) errors.taxId = "tax_id";
  } else if (taxId.length > customerInputLimits.taxId) errors.taxId = "tax_id_length";
  if (customer.address.length > customerInputLimits.address) errors.address = "address_length";
  return errors;
}

const LENGTHS: Record<string, number> = { name_length: customerInputLimits.name, tax_id_length: customerInputLimits.taxId, address_length: customerInputLimits.address };

/** The words for one error of a customer or an invoice, whichever side found it. */
export function invoicingErrorText(t: TFunction, code: string): string {
  if (code in LENGTHS) return t("business.settings.profile_error_length", { count: LENGTHS[code] });
  if (code === "phone_region") return t("business.settings.profile_error_phone_region");
  if (code === "invalid") return t("business.invoicing.invalid");
  return t([`business.invoicing_preview.error_${code === "phone_empty" ? "phone_length" : code}`, "business.invoicing.invalid"]);
}
