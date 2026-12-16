import filerTaxIdLength from "@cuadrao/shared/filer-tax-id.json";

/** An RNC or cédula written the way its length names it; any other value as it came. */
export function formatRnc(value: string): string {
  const digits = value.replace(/\D/g, "");
  if (digits.length === filerTaxIdLength.rnc) return `${digits.slice(0, 1)}-${digits.slice(1, 3)}-${digits.slice(3, 8)}-${digits.slice(8)}`;
  if (digits.length === filerTaxIdLength.cedula) return `${digits.slice(0, 3)}-${digits.slice(3, 10)}-${digits.slice(10)}`;
  return value;
}
