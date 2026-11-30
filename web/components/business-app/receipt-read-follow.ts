"use client";

import { useEffect, useRef, useState } from "react";
import type { ReceiptDetail } from "@/lib/business-api";
import type { BusinessDataSource } from "./business-data";
import { useListFollow } from "./list-follow";

/** After this long reading with the tab shown, the record says the read is still going and offers to check the current record. */
export const READ_NOTICE_MS = 2 * 60 * 1000;

/**
 * The open record follows the workspace's lists while the server says its read is pending: each change the record
 * may not show reads it once, until the notice shows. `begin` is for every other read of the record, so a change
 * counted while one was out is still read. Nothing here asks the server on a timer.
 */
export function useReceiptReadFollow({ source, receiptId, pending, records, onRead }: {
  source: Pick<BusinessDataSource, "receipt">;
  receiptId: string;
  pending: boolean;
  records: { listChanges?: number; listChecks?: number; listVersion?: string | null };
  onRead: (next: ReceiptDetail) => void;
}) {
  const latest = useRef(onRead);
  useEffect(() => { latest.current = onRead; });
  const { begin, owed } = useListFollow(records);
  const [stalled, setStalled] = useState(false);
  useEffect(() => {
    if (!pending) return;
    let left = READ_NOTICE_MS;
    let since: number | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const count = () => {
      if (document.visibilityState === "hidden") {
        if (since === null) return;
        clearTimeout(timer);
        left -= Date.now() - since;
        since = null;
      } else if (since === null) {
        since = Date.now();
        timer = setTimeout(() => setStalled(true), left);
      }
    };
    count();
    document.addEventListener("visibilitychange", count);
    return () => { clearTimeout(timer); document.removeEventListener("visibilitychange", count); setStalled(false); };
  }, [pending, receiptId]);
  const asking = useRef<AbortController | null>(null);
  useEffect(() => () => { asking.current?.abort(); asking.current = null; }, [source, receiptId]);
  useEffect(() => {
    if (!pending || stalled || asking.current || !owed()) return;
    const controller = new AbortController();
    asking.current = controller;
    const shown = begin();
    source.receipt(receiptId, controller.signal).then((next) => {
      if (controller.signal.aborted) return;
      shown();
      latest.current(next);
    }, () => {}).finally(() => { if (asking.current === controller) asking.current = null; });
  }, [source, receiptId, pending, stalled, records.listChanges, records.listVersion, records.listChecks, begin, owed]);
  return { begin, stalled: pending && stalled };
}
