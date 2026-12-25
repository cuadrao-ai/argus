/** Pieces of Facturación that do nothing yet. */
const HIDDEN = ["email", "payments", "corrections", "delivery", "balance", "schedules"] as const;
export type InvoicePiece = typeof HIDDEN[number];
export const invoicePieceShown = (piece: InvoicePiece): boolean => !HIDDEN.includes(piece);
