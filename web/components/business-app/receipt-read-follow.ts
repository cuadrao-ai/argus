"use client";

import { useEffect, useRef, useState } from "react";
import type { ReceiptDetail } from "@/lib/business-api";
import type { BusinessDataSource } from "./business-data";
import { useListFollow } from "./list-follow";

/** After this long reading, the record says the read is still going and offers to check the current record. */
export const READ_NOTICE_MS = 2 * 60 * 1000;

/**
 * The open record follows the workspace's lists while the server says its read is pending: each change the record
 * may not show reads it once. `begin` is for every other read of the record, so a change counted while one was out
 * is still read. Nothing here asks the server on a timer.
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
  const asking = useRef<AbortController | null>(null);
  useEffect(() => () => { asking.current?.abort(); asking.current = null; }, [source, receiptId]);
  useEffect(() => {
    if (!pending || asking.current || !owed()) return;
    const controller = new AbortController();
    asking.current = controller;
    const shown = begin();
    source.receipt(receiptId, controller.signal).then((next) => {
      if (controller.signal.aborted) return;
      shown();
      latest.current(next);
    }, () => {}).finally(() => { if (asking.current === controller) asking.current = null; });
  }, [source, receiptId, pending, records.listChanges, records.listVersion, records.listChecks, begin, owed]);
  const [stalled, setStalled] = useState(false);
  useEffect(() => {
    if (!pending) return;
    const timer = setTimeout(() => setStalled(true), READ_NOTICE_MS);
    return () => { clearTimeout(timer); setStalled(false); };
  }, [pending, receiptId]);
  return { begin, stalled: pending && stalled };
}
