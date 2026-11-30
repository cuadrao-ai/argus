"use client";

import { useEffect, useRef } from "react";
import type { ReceiptDetail } from "@/lib/business-api";
import type { BusinessDataSource } from "./business-data";

export function useReceiptReadFollow({ source, receiptId, pending, listChanges, listChecks, onRead }: {
  source: Pick<BusinessDataSource, "receipt">;
  receiptId: string;
  pending: boolean;
  listChanges: number;
  listChecks: number;
  onRead: (next: ReceiptDetail) => void;
}) {
  const latest = useRef(onRead);
  useEffect(() => { latest.current = onRead; });
  const followedChange = useRef(listChanges);
  const asking = useRef<AbortController | null>(null);
  useEffect(() => () => { asking.current?.abort(); asking.current = null; }, [source, receiptId]);
  useEffect(() => {
    if (!pending) { followedChange.current = listChanges; return; }
    if (followedChange.current === listChanges || asking.current) return;
    const controller = new AbortController();
    asking.current = controller;
    source.receipt(receiptId, controller.signal).then((next) => {
      if (controller.signal.aborted) return;
      followedChange.current = listChanges;
      latest.current(next);
    }, () => {}).finally(() => { if (asking.current === controller) asking.current = null; });
  }, [source, receiptId, pending, listChanges, listChecks]);
}
