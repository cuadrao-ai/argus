"use client";

import { useCallback, useEffect, useLayoutEffect, useRef } from "react";
import type { ReceiptDetail } from "@/lib/business-api";
import { useBusiness } from "./BusinessWorkspace";
import { useWorkspaceChanged } from "./workspace-changes";

export default function ReceiptSeenBoundary({ receipt, hydrated }: { receipt: Pick<ReceiptDetail, "id" | "activity">; hydrated: boolean }) {
  const { source } = useBusiness();
  const changed = useWorkspaceChanged();
  const sentinel = useRef<HTMLDivElement>(null);
  const acknowledged = useRef<string | null>(null);
  const inFlight = useRef<{ id: string; cursor: string } | null>(null);
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const identity = useRef({ id: receipt.id, cursor: receipt.activity?.completion_cursor });
  useLayoutEffect(() => { identity.current = { id: receipt.id, cursor: receipt.activity?.completion_cursor }; }, [receipt.id, receipt.activity?.completion_cursor]);
  const cursor = receipt.activity?.completion_cursor;
  // A record the server already counts as seen has nothing to mark.
  const unread = receipt.activity?.unread === true;
  const mark = useCallback(async () => {
    if (!hydrated || !cursor || !unread || !source.markReceiptRead || (inFlight.current?.id === receipt.id && inFlight.current?.cursor === cursor) || acknowledged.current === cursor) return;
    const request = { id: receipt.id, cursor };
    inFlight.current = request;
    try {
      const result = await source.markReceiptRead(receipt.id, cursor);
      if (mounted.current && identity.current.id === receipt.id && identity.current.cursor === cursor && result.completion_cursor === cursor && !result.unread) { acknowledged.current = cursor; changed(["lists"]); }
    } catch { /* A failed acknowledgement leaves the server boundary unchanged. */ }
    finally { if (inFlight.current === request) inFlight.current = null; }
  }, [hydrated, cursor, unread, source, receipt.id, changed]);
  useEffect(() => {
    if (!hydrated || !cursor || !sentinel.current) return;
    let intersects = false;
    const visible = () => { if (intersects && document.visibilityState !== "hidden" && document.hasFocus()) void mark(); };
    const observer = new IntersectionObserver((entries) => { intersects = entries.some((entry) => entry.isIntersecting); visible(); });
    // The boundary closes its record, so any of the record in view counts, not only its last line below the fold.
    observer.observe(sentinel.current.parentElement ?? sentinel.current);
    window.addEventListener("focus", visible);
    document.addEventListener("visibilitychange", visible);
    return () => { observer.disconnect(); window.removeEventListener("focus", visible); document.removeEventListener("visibilitychange", visible); };
  }, [hydrated, cursor, mark]);
  return <div ref={sentinel} data-testid="receipt-canonical-content" />;
}
