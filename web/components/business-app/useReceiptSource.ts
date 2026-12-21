"use client";

import { useCallback, useEffect, useEffectEvent, useState } from "react";
import { saveBlobDownload } from "@/lib/save-blob-download";
import { RECEIPT_SOURCE_TIMEOUT_MS, type GrantedSpace, type ReceiptFilePurpose } from "@/lib/business-api";
import { blobDataUrl, forgetReceiptPreview, keptReceiptPreview, loadReceiptPreview } from "@/lib/receipt-preview-cache";
import type { BusinessDataSource } from "./business-data";
import { useShownRecord } from "./useShownRecord";
import { useBusiness } from "./BusinessWorkspace";

type ReceiptFile = { id: string; preview_media_type?: string | null; source_receipt_id?: string };
export function previewFile(file: ReceiptFile): ReceiptFile {
  return file.source_receipt_id ? { id: file.source_receipt_id, preview_media_type: file.preview_media_type } : file;
}
export type ReadReceiptFile = (id: string, signal: AbortSignal, purpose: ReceiptFilePurpose) => Promise<Blob>;
export type ReceiptSourceState = { kind: "loading" } | { kind: "download" } | { kind: "ready"; url: string; blob: Blob; sourceId: string } | { kind: "failed" };

export function receiptFilePurpose(grant: GrantedSpace | null, previewType?: string | null): ReceiptFilePurpose | null {
  const canRead = grant?.permissions?.includes("read") ?? grant?.capabilities?.includes("read");
  if (!canRead) return null;
  if (previewType) return "preview";
  return grant?.permissions?.includes("download") ? "source" : null;
}

/** What names one preview: the person, the Business grant and the file as the server serves it. */
export function receiptPreviewKey(userId: string | null | undefined, grant: GrantedSpace | null, file: ReceiptFile): string {
  return JSON.stringify([userId, grant?.space_id, grant?.grant_id, file.id, file.preview_media_type]);
}

/** Starts a record's preview before its viewer mounts: opening a row and a neighbour ask for it beside the dossier. */
export function preloadReceiptPreview(source: BusinessDataSource, userId: string | null | undefined, grant: GrantedSpace | null, row: ReceiptFile): Promise<unknown> | null {
  const file = previewFile(row);
  if (receiptFilePurpose(grant, file.preview_media_type) !== "preview") return null;
  return loadReceiptPreview(receiptPreviewKey(userId, grant, file), () => source.receiptSource(file.id, { purpose: "preview" })).catch(() => undefined);
}

export function useReceiptSource(file?: ReceiptFile, read?: ReadReceiptFile, partReading?: boolean) {
  const { source, userId, chosen } = useBusiness();
  const id = file?.id;
  const purpose = receiptFilePurpose(chosen, file?.preview_media_type);
  const canDownload = chosen?.permissions?.includes("download") === true;
  const identity = JSON.stringify([userId, chosen?.space_id, chosen?.grant_id, id, file?.preview_media_type, purpose, canDownload]);
  // The record's own original is kept for the session; a supporting file read through its own reader is not.
  const kept = id && purpose === "preview" && !read ? receiptPreviewKey(userId, chosen, { id, preview_media_type: file?.preview_media_type }) : null;
  const shown = useShownRecord(identity);
  const [answer, setAnswer] = useState<{ identity: string; state: ReceiptSourceState; retryAfterRead?: boolean }>();
  const [retry, setRetry] = useState(0);
  const reload = useCallback(() => {
    if (kept) forgetReceiptPreview(kept);
    setAnswer(undefined);
    setRetry(value => value + 1);
  }, [kept]);
  const startedDuringRead = useEffectEvent(() => partReading === true);

  const fetchFile = useCallback((id: string, purpose: ReceiptFilePurpose, signal: AbortSignal) =>
    read ? read(id, signal, purpose) : source.receiptSource(id, { purpose, signal }), [read, source]);

  useEffect(() => {
    if (!id || purpose !== "preview") return;
    const abort = new AbortController();
    const retryAfterRead = startedDuringRead();
    const bytes = kept
      ? loadReceiptPreview(kept, () => source.receiptSource(id, { purpose }))
      : fetchFile(id, purpose, abort.signal).then(async blob => ({ url: await blobDataUrl(blob), blob }));
    bytes.then(({ url, blob }) => {
      if (!abort.signal.aborted) setAnswer({ identity, state: { kind: "ready", url, blob, sourceId: id } });
    }).catch(() => {
      if (!abort.signal.aborted) setAnswer({ identity, state: { kind: "failed" }, retryAfterRead });
    });
    return () => abort.abort();
  }, [identity, id, purpose, retry, fetchFile, kept, source]);

  useEffect(() => {
    // A failed preview requested during the read gets one more attempt when the dossier says the read ended.
    if (partReading === false && answer?.identity === identity && answer.retryAfterRead) reload();
  }, [partReading, identity, answer, reload]);

  const held = kept ? keptReceiptPreview(kept) : undefined;
  const current: ReceiptSourceState = !purpose ? { kind: "failed" } : purpose === "source" ? { kind: "download" }
    : answer?.identity === identity ? answer.state
    : held && id ? { kind: "ready", url: held.url, blob: held.blob, sourceId: id } : { kind: "loading" };

  // The viewer never supplies bytes to a save or open-tab action. Both go back
  // through the attachment endpoint with the grant active at the time of the click.
  const [failure, setFailure] = useState<{ identity: string; retry: () => void }>();
  async function takeCopy(filename?: string) {
    if (!id || !canDownload || !shown(identity)) return;
    setFailure(undefined);
    const tab = filename === undefined ? window.open("", "_blank") : null;
    if (filename === undefined && !tab) { setFailure({ identity, retry: () => void takeCopy(filename) }); return; }
    if (tab) tab.opener = null;
    try {
      const blob = await fetchFile(id, "source", AbortSignal.timeout(RECEIPT_SOURCE_TIMEOUT_MS));
      if (!shown(identity)) { tab?.close(); return; }
      if (filename !== undefined) saveBlobDownload(blob, filename);
      else if (tab) {
        if (!file?.preview_media_type || blob.type !== file.preview_media_type) throw new Error("Unsupported original");
        const url = URL.createObjectURL(blob);
        try { tab.location.replace(url); }
        finally { window.setTimeout(() => URL.revokeObjectURL(url), 30_000); }
      }
    } catch {
      tab?.close();
      if (shown(identity)) setFailure({ identity, retry: () => void takeCopy(filename) });
    }
  }

  return {
    current,
    takeCopy: canDownload && (current.kind === "ready" || current.kind === "download") ? takeCopy : undefined,
    reload,
    retryCopy: failure?.identity === identity ? failure.retry : undefined,
  };
}
