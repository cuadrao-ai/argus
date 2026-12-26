/** Pieces of Facturación that the connected screens do not show. The example shows them all. */
const HIDDEN = ["email", "payments", "corrections", "delivery", "balance", "schedules", "currency"] as const;
export type InvoicePiece = typeof HIDDEN[number];
export const invoicePieceShown = (piece: InvoicePiece): boolean => !HIDDEN.includes(piece);
