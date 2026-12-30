/** Pieces of Facturación that do nothing yet. The connected screens hide them all, and the example all but the choice of currency. */
const HIDDEN = ["email", "payments", "corrections", "delivery", "balance", "schedules", "currency"] as const;
type InvoicePiece = typeof HIDDEN[number];
export const invoicePieceShown = (piece: InvoicePiece): boolean => !HIDDEN.includes(piece);
