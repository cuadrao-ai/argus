"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { InvoiceProblem, countedSend, filesHere, type SavedInvoice } from "@/lib/business-invoices-api";

/** When the open invoice is read again, in seconds from the answer to Emitir or from the moment it opens from the list. */
const SCHEDULES = { issue: [5, 10, 15, 25, 45, 90], list: [0, 5, 10, 20, 40, 85] } as const;
/** One opening of an invoice. A new object starts its reads again. */
export type ReadsSession = { id: string; origin: keyof typeof SCHEDULES };
export type Clock = { now: () => number; setTimeout: (run: () => void, ms: number) => unknown; clearTimeout: (timer: unknown) => void };
export const systemClock: Clock = { now: () => Date.now(), setTimeout: (run, ms) => setTimeout(run, ms), clearTimeout: timer => clearTimeout(timer as ReturnType<typeof setTimeout>) };

/** A sent invoice whose state can still change, or whose files are not here yet. */
function awaitsAnswer(record: SavedInvoice | null): boolean {
  if (!record || !countedSend(record)) return false;
  return record.stage === "processing" || record.stage === "uncertain" || filesHere(record) === false;
}
type ReadAnswer = SavedInvoice | "failed" | "refused";
const endsReads = (error: unknown) => error instanceof InvoiceProblem && [401, 403, 404].includes(error.status);

/** One read at a time, only while the page shows. `check` is the person asking: it takes the answer of a read that already runs. `checked` counts the checks of the person that ended. */
export function useInvoiceReads({ session, record, read, onRecord, onRefused, clock = systemClock }: {
  session: ReadsSession | null;
  record: SavedInvoice | null;
  read: (id: string, signal: AbortSignal) => Promise<SavedInvoice>;
  onRecord: (record: SavedInvoice) => void;
  onRefused: (error: unknown) => void;
  clock?: Clock;
}) {
  const [ended, setEnded] = useState<ReadsSession | null>(null), [failed, setFailed] = useState<ReadsSession | null>(null);
  const [checking, setChecking] = useState<ReadsSession | null>(null), [checked, setChecked] = useState(0);
  const live = useRef({ record, read, onRecord, onRefused }), reading = useRef<{ signal: AbortSignal; answer: Promise<ReadAnswer> } | null>(null), asking = useRef<AbortSignal | null>(null), open = useRef<AbortSignal | null>(null);
  useEffect(() => { live.current = { record, read, onRecord, onRefused }; });
  const readOnce = useCallback((id: string, signal: AbortSignal) => {
    const ask = async (): Promise<ReadAnswer> => {
      try {
        const next = await live.current.read(id, signal);
        if (!signal.aborted) live.current.onRecord(next);
        return next;
      } catch (error) {
        if (signal.aborted || !endsReads(error)) return "failed";
        live.current.onRefused(error);
        return "refused";
      }
    };
    const answer = ask().finally(() => { if (reading.current?.signal === signal) reading.current = null; });
    reading.current = { signal, answer };
    return answer;
  }, []);
  useEffect(() => {
    if (!session || !awaitsAnswer(live.current.record)) return;
    const offsets = SCHEDULES[session.origin], start = clock.now(), abort = new AbortController();
    let next = 0, timer: unknown = null, pending = true;
    open.current = abort.signal;
    const end = () => { pending = false; clock.clearTimeout(timer); setEnded(session); };
    const tick = () => {
      clock.clearTimeout(timer);
      if (!pending || reading.current || document.visibilityState === "hidden") return;
      const elapsed = clock.now() - start;
      let due = false;
      while (next < offsets.length && offsets[next] * 1000 <= elapsed) { next += 1; due = true; }
      if (due) void readOnce(session.id, abort.signal).then(answer => { if (!pending) return; if (answer === "refused" || answer !== "failed" && !awaitsAnswer(answer)) end(); else tick(); });
      else if (next === offsets.length) end();
      else timer = clock.setTimeout(tick, offsets[next] * 1000 - elapsed);
    };
    document.addEventListener("visibilitychange", tick);
    tick();
    return () => {
      pending = false; clock.clearTimeout(timer); abort.abort(); document.removeEventListener("visibilitychange", tick);
      // A read that was cut short is not in flight for the next opening.
      if (reading.current?.signal === abort.signal) reading.current = null;
    };
  }, [session, clock, readOnce]);
  const check = useCallback(() => {
    const signal = open.current;
    if (!session || !signal || signal.aborted || asking.current === signal) return;
    asking.current = signal; setFailed(null); setChecking(session);
    void (reading.current?.answer ?? readOnce(session.id, signal)).then(answer => {
      if (signal.aborted) return;
      asking.current = null;
      setChecking(null); setChecked(count => count + 1);
      if (answer === "failed" || answer === "refused") setFailed(session);
    });
  }, [session, readOnce]);
  const waiting = session !== null && awaitsAnswer(record);
  return { reading: waiting && ended !== session, ended: waiting && ended === session, failed: session !== null && failed === session, checking: session !== null && checking === session, checked, check };
}
