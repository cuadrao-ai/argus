import type { ReceiptSummary } from "@/lib/business-api";

/** The Bandeja's receipt rows in the server's order. An email's own document lives inside its email row, never here. */
export function bandejaReceipts<T extends Pick<ReceiptSummary, "email_original">>(items: readonly T[]): T[] {
  return items.filter((receipt) => !receipt.email_original);
}

let titleFocusPending: string | null = null;

/** Only the receipt opened by Aprobar y siguiente can take its heading focus, once. */
export function handTitleFocus(receiptId: string): void {
  titleFocusPending = receiptId;
}

export function takeTitleFocus(receiptId: string): boolean {
  if (titleFocusPending !== receiptId) return false;
  titleFocusPending = null;
  return true;
}

export function clearTitleFocusUnless(recordId?: string): void {
  if (titleFocusPending !== recordId) titleFocusPending = null;
}
