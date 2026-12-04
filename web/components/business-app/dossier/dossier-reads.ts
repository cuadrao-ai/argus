import { useEffect } from "react";
import type { BusinessDossier } from "@/lib/business-dossier";
import { getChosenGrant } from "@/lib/business-grant";
import type { BusinessDataSource } from "../business-data";
import { useBusiness } from "../BusinessWorkspace";
import { useBusinessCache } from "../read-cache-context";
import { preloadReceiptPreview } from "../useReceiptSource";
import { useWorkspaceChangeCount } from "../workspace-changes";
import { rowRecord, useHeldRows } from "./held-rows";

/** Dossier reads still out, per source, so an open and a prefetch of one record share one request. */
const reading = new WeakMap<object, Map<string, Promise<BusinessDossier>>>();

/** Which writes the workspace has announced: a read begun before a later one is never joined, since it may not show it. */
export function useReadEpoch(): string {
  const { revision } = useBusiness();
  return [revision, useWorkspaceChangeCount("lists"), useWorkspaceChangeCount("record")].join(".");
}

/** One dossier read per record and epoch at a time: a read asked while another is out joins it. */
export function readDossier(source: Pick<BusinessDataSource, "dossier">, draftId: string, epoch: string): Promise<BusinessDossier> {
  const out = reading.get(source) ?? new Map<string, Promise<BusinessDossier>>();
  reading.set(source, out);
  const key = `${getChosenGrant() ?? ""}|${epoch}|${draftId}`;
  const held = out.get(key);
  if (held) return held;
  const read = source.dossier(draftId).finally(() => { if (out.get(key) === read) out.delete(key); });
  out.set(key, read);
  return read;
}

/**
 * Once the open record is on screen, reads the record after it and then the one before it, dossier and preview,
 * into the read cache and the preview cache, so a move to either paints from memory. A save empties the read cache,
 * so the reads run again after one; a neighbour already kept is not asked for again.
 */
export function useNeighborPrefetch(receiptId: string | undefined, receiptIds: readonly string[], ready: boolean) {
  const { source, userId, chosen } = useBusiness();
  const cache = useBusinessCache(source);
  const heldRows = useHeldRows();
  const epoch = useReadEpoch();
  const run = receiptIds.join("|");
  useEffect(() => {
    if (!ready || !receiptId) return;
    const ids = run.split("|");
    const at = ids.indexOf(receiptId);
    if (at < 0) return;
    let live = true;
    void (async () => {
      for (const id of [ids[at + 1], ids[at - 1]]) {
        const row = id ? heldRows().get(id) : undefined;
        const record = rowRecord(row);
        if (!live || !row || !record) continue;
        const kept = cache.kept<BusinessDossier>(["dossier", record.draftId]);
        const keep = kept ? null : cache.begin<BusinessDossier>(["dossier", record.draftId]);
        await Promise.all([
          keep ? readDossier(source, record.draftId, epoch).then(keep, () => undefined) : null,
          preloadReceiptPreview(source, userId, chosen, row),
        ]);
      }
    })();
    return () => { live = false; };
  }, [ready, receiptId, run, heldRows, cache, source, userId, chosen, epoch]);
}
