import type { TFunction } from "i18next";
import lines from "@cuadrao/shared/invoice-lines.json";
import { group } from "@/lib/money-entry";
import { UNKNOWN_VALUE } from "../business-format";
import { hundredths, type InvoiceItem } from "./invoice-preview-model";

const unitWord = (t: TFunction, code: number, count: number) => t(`business.invoicing.unit_${code}`, { count });

/** The name of a unit in a list or a chip: «Litro». */
export const unitName = (t: TFunction, code: number): string => unitWord(t, code, 1);

/** The unit that a line prints, by the server's rule: a product without one has the default, and a service never has one. `invoice-ready-cases.json` is the table that both run. */
export const printedUnit = (line: Pick<InvoiceItem, "classification"> & { unit?: number }): number | null =>
  line.classification === "goods" ? line.unit ?? lines.units.default : null;

/** A quantity as an invoice writes it: «4 litros», «1 litro», or only «4» without a unit. */
export function quantityText(t: TFunction, quantity: string, unit: number | null): string {
  if (hundredths(quantity) === null) return UNKNOWN_VALUE;
  const plain = quantity.trim().replace(",", "."), shown = group(plain);
  return unit === null ? shown : `${shown} ${unitWord(t, unit, Number(plain)).toLowerCase()}`;
}
