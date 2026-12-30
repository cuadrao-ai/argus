import { businessDay } from "@/lib/business-day";
import { shiftDay } from "../foundation/DatePicker";
import type { InvoicePreview } from "./invoice-preview-model";

/** The answer to «Vence en»: some days after the date of the invoice, or a date of its own. */
export type Due = number | string;
export const DUE_DAYS: readonly number[] = [7, 15, 30];
const FIRST_DUE = 15;

type Dates = Pick<InvoicePreview, "issuedOn" | "dueOn" | "fiscalInput">;
const daysAfter = (issuedOn: string, days: number) => shiftDay(issuedOn || businessDay(), days);

/** The answer that an invoice holds. One that is paid at once holds none, so a credit starts with the usual one. */
export function dueAnswer({ issuedOn, dueOn, fiscalInput }: Dates): Due {
  return fiscalInput.payment_type === "credit" ? DUE_DAYS.find(days => daysAfter(issuedOn, days) === dueOn) ?? dueOn : FIRST_DUE;
}
/** The due date of an invoice. The server wants one on every invoice, and one that is paid at once is due on its own date. */
export function dueDate({ issuedOn, fiscalInput }: Omit<Dates, "dueOn">, answer: Due): string {
  if (fiscalInput.payment_type !== "credit") return issuedOn;
  return typeof answer === "number" ? daysAfter(issuedOn, answer) : answer;
}
