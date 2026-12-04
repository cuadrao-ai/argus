import type { ReceiptSummary } from "@/lib/business-api";

/** The Todos rows the Bandeja read last, as the read cache keeps them; the dossier over the Bandeja opens and moves from them too. */
export type KeptArrivals = { items: ReceiptSummary[]; version: string | null; checks: number };
export const ARRIVALS = ["receipts", "all"];
