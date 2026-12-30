import { mock } from "bun:test";

const { invoicePieceShown: listed } = await import("@/components/business-app/invoicing/invoice-hidden-pieces");
export type InvoicePiece = Parameters<typeof listed>[0];
const back = new Set<InvoicePiece>();

/**
 * For a file that proves a hidden piece of Facturación still works: a name in the set that this returns counts as taken
 * out of the list of hidden pieces. Every other piece stays as the list has it.
 */
export function invoicePiecesBack(...pieces: InvoicePiece[]): Set<InvoicePiece> {
  back.clear();
  for (const piece of pieces) back.add(piece);
  mock.module("@/components/business-app/invoicing/invoice-hidden-pieces", () => ({ invoicePieceShown: (piece: InvoicePiece) => back.has(piece) || listed(piece) }));
  return back;
}
