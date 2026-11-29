"use client";

import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { saveBlobDownload } from "@/lib/save-blob-download";
import { RECEIPT_SOURCE_TIMEOUT_MS, type GrantedSpace, type ReceiptFilePurpose } from "@/lib/business-api";
import { useShownRecord } from "./useShownRecord";
import { showToast } from "./foundation/toasts";
import { useBusiness } from "./BusinessWorkspace";

type ReceiptFile = { id: string; preview_media_type?: string | null };
export type ReadReceiptFile = (id: string, signal: AbortSignal, purpose: ReceiptFilePurpose) => Promise<Blob>;
export type ReceiptSourceState = { kind: "loading" } | { kind: "download" } | { kind: "ready"; url: string; blob: Blob; sourceId: string } | { kind: "failed" };

export function receiptFilePurpose(grant: GrantedSpace | null, previewType?: string | null): ReceiptFilePurpose | null {
  const canRead = grant?.permissions?.includes("read") ?? grant?.capabilities?.includes("read");
  if (!canRead) return null;
  if (previewType) return "preview";
  return grant?.permissions?.includes("download") ? "source" : null;
}

export function useReceiptSource(file?: ReceiptFile, read?: ReadReceiptFile) {
  const { source, userId, chosen } = useBusiness();
  const id = file?.id;
  const purpose = receiptFilePurpose(chosen, file?.preview_media_type);
  const canDownload = chosen?.permissions?.includes("download") === true;
  const identity = JSON.stringify([userId, chosen?.space_id, chosen?.grant_id, id, file?.preview_media_type, purpose, canDownload]);
  const shown = useShownRecord(identity);
  const { t } = useTranslation();
  const [answer, setAnswer] = useState<{ identity: string; state: ReceiptSourceState }>();
  const [retry, setRetry] = useState(0);

  const fetchFile = useCallback((id: string, purpose: ReceiptFilePurpose, signal: AbortSignal) =>
    read ? read(id, signal, purpose) : source.receiptSource(id, { purpose, signal }), [read, source]);

  useEffect(() => {
    if (!id || purpose !== "preview") return;
    const abort = new AbortController();
    const bytes = fetchFile(id, purpose, abort.signal);
    bytes.then(blob => new Promise<{ url: string; blob: Blob }>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve({ url: String(reader.result), blob });
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(blob);
    })).then(({ url, blob }) => {
      if (!abort.signal.aborted) setAnswer({ identity, state: { kind: "ready", url, blob, sourceId: id } });
    }).catch(() => {
      if (!abort.signal.aborted) setAnswer({ identity, state: { kind: "failed" } });
    });
    return () => abort.abort();
  }, [identity, id, purpose, retry, fetchFile]);

  const current: ReceiptSourceState = !purpose ? { kind: "failed" } : purpose === "source" ? { kind: "download" }
    : answer?.identity === identity ? answer.state : { kind: "loading" };

  // The viewer never supplies bytes to a save or open-tab action. Both go back
  // through the attachment endpoint with the grant active at the time of the click.
  async function takeCopy(filename?: string) {
    if (!id || !canDownload || !shown(identity)) return;
    const tab = filename === undefined ? window.open("", "_blank") : null;
    if (filename === undefined && !tab) return;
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
      if (shown(identity)) showToast({ kind: "info", text: t("business.review.source_error") });
    }
  }

  return {
    current,
    takeCopy: canDownload && (current.kind === "ready" || current.kind === "download") ? takeCopy : undefined,
    reload: () => { setAnswer(undefined); setRetry(value => value + 1); },
  };
}
