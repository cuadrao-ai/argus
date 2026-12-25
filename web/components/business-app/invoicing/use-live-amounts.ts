"use client";

import { useEffect, useRef, useState } from "react";
import type { DraftAmounts } from "@/lib/business-invoices-api";
import { systemClock, type Clock } from "./use-invoice-reads";

/** Nothing is asked until `key` changes. The last amounts stay during a request; a failed one leaves none. */
export function useLiveAmounts({ key, saved, paused, ask, clock = systemClock }: { key: string; saved: { key: string; amounts: DraftAmounts } | null; paused: boolean; ask: (signal: AbortSignal) => Promise<DraftAmounts>; clock?: Clock }): DraftAmounts | null {
  const [answer, setAnswer] = useState<{ amounts: DraftAmounts | null } | null>(null);
  const live = useRef(ask), untouched = useRef<string | null>(key);
  useEffect(() => { live.current = ask; });
  const known = saved?.key === key;
  useEffect(() => {
    if (key !== untouched.current) untouched.current = null;
    if (known || untouched.current !== null) { setAnswer(null); return; }
    if (paused) return;
    const abort = new AbortController();
    const timer = clock.setTimeout(() => void live.current(abort.signal).catch(() => null).then(amounts => { if (!abort.signal.aborted) setAnswer({ amounts }); }), 500);
    return () => { clock.clearTimeout(timer); abort.abort(); };
  }, [key, known, paused, clock]);
  return known ? saved.amounts : answer ? answer.amounts : saved?.amounts ?? null;
}
