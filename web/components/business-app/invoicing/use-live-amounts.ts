"use client";

import { useEffect, useRef, useState } from "react";
import type { DraftAmounts } from "@/lib/business-invoices-api";
import { systemClock, type Clock } from "./use-invoice-reads";

/** `amounts` belong to what is typed now, or nobody knows them. Then `room` is the last ones that showed: «-» takes their place, so nothing moves. */
export type LiveAmounts = { amounts: DraftAmounts | null; room: DraftAmounts | null };

/** Nothing is asked until `key` changes. An answer shows only for the `key` that asked for it. */
export function useLiveAmounts({ key, saved, paused, ask, clock = systemClock }: { key: string; saved: { key: string; amounts: DraftAmounts } | null; paused: boolean; ask: (signal: AbortSignal) => Promise<DraftAmounts>; clock?: Clock }): LiveAmounts {
  const [answer, setAnswer] = useState<{ key: string; amounts: DraftAmounts } | null>(null);
  const live = useRef(ask), untouched = useRef<string | null>(key);
  useEffect(() => { live.current = ask; });
  const known = saved?.key === key;
  useEffect(() => {
    if (key !== untouched.current) untouched.current = null;
    if (known || untouched.current !== null) { setAnswer(null); return; }
    if (paused) return;
    const abort = new AbortController();
    const timer = clock.setTimeout(() => void live.current(abort.signal).then(amounts => { if (!abort.signal.aborted) setAnswer({ key, amounts }); }, () => undefined), 500);
    return () => { clock.clearTimeout(timer); abort.abort(); };
  }, [key, known, paused, clock]);
  const amounts = known ? saved.amounts : answer?.key === key ? answer.amounts : null;
  return { amounts, room: amounts ? null : answer?.amounts ?? saved?.amounts ?? null };
}
