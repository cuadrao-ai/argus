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

type ReceiptAddress = { receipt_id: string | null; draft_id?: string | null };

/** The answer names a draft or upload. A child's source receipt is a preview, never its address. */
export function receiptTarget(id: string, row?: Pick<ReceiptSummary, "source_receipt_id"> | ReceiptAddress) {
  if (row && "receipt_id" in row) {
    if (row.receipt_id === null && row.draft_id) return { kind: "draft" as const, draftId: row.draft_id };
    return { kind: "receipt" as const, receiptId: row.receipt_id ?? id };
  }
  return row?.source_receipt_id ? { kind: "draft" as const, draftId: id } : { kind: "receipt" as const, receiptId: id };
}

/** A row being read, deleted, accepted or with no draft has no record to open yet: its receipt read says what it is. */
export function rowRecord(row: ReceiptSummary | undefined): RowRecord | null {
  const group = row?.bandeja_group;
  if (!row || !group?.draft_id || group.version == null || group.group === "reading" || row.bandeja?.leyendo) return null;
  return { draftId: group.draft_id, version: group.version, activity: row.activity ?? null };
}
