import { useCallback } from "react";
import type { ReceiptActivity, ReceiptSummary } from "@/lib/business-api";
import { useBusiness } from "../BusinessWorkspace";
import { useBusinessCache } from "../read-cache-context";
import { ARRIVALS, type KeptArrivals } from "../recepcion/kept-arrivals";

/**
 * The receipt rows the workspace already holds, by id, as the server last listed them: the Todos rows the Bandeja
 * kept, overlaid with the Bandeja list the change check keeps current. Opening a record, its neighbours and the jump
 * card read these, so nothing asks the server again for what a list already answered.
 */
export function useHeldRows(): () => ReadonlyMap<string, ReceiptSummary> {
  const { source, records } = useBusiness();
  const cache = useBusinessCache(source);
  const inbox = records.inbox;
  return useCallback(() => new Map([...cache.kept<KeptArrivals>(ARRIVALS)?.items ?? [], ...inbox ?? []].map((row) => [row.id, row])), [cache, inbox]);
}

/** What the dossier needs from a row to open its prepared record: the draft and version an approval names, and the seen cursor. */
export type RowRecord = Readonly<{ draftId: string; version: number; activity: ReceiptActivity | null }>;

/** A created document opens its own dossier, even without a standing (accepted or deleted). */
export function receiptTarget(id: string, row: ReceiptSummary | undefined) {
  return row?.source_receipt_id ? { kind: "draft" as const, draftId: id } : { kind: "receipt" as const, receiptId: id };
}

/** A row being read, deleted, accepted or with no draft has no record to open yet: its receipt read says what it is. */
export function rowRecord(row: ReceiptSummary | undefined): RowRecord | null {
  const group = row?.bandeja_group;
  if (!row || !group?.draft_id || group.version == null || group.group === "reading" || row.bandeja?.leyendo) return null;
  return { draftId: group.draft_id, version: group.version, activity: row.activity ?? null };
}
