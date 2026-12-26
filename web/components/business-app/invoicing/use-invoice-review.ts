"use client";

import { useEffect, useEffectEvent, useRef, useState } from "react";
import { InvoiceProblem, countedSend, type InvoiceReview, type ListedInvoice, type PrintedInvoice, type SavedInvoice } from "@/lib/business-invoices-api";
import { referenceCode } from "@/lib/failure-screen";
import { refusalOf, type Refusal } from "./invoice-words";
import { systemClock, type Clock } from "./use-invoice-reads";

/** How long Emitir shows before a tap on it counts, so a tap meant for the button that was in its place sends nothing. A press on it before that starts the wait again, so someone who keeps clicking there sends nothing. The click of such a press never counts, however late the person lets go. */
const SHOWN_MS = 600;
/** After a tap with no answer the server can still be recording the send, so the screen reads this much later. */
const UNANSWERED_MS = 3000;

type NotSent = { diagnostic: string | null | undefined; reference?: string };
export type ReviewNotice = "changed" | NotSent;
/** `tappable`: Emitir counts a tap. `unanswered`: the tap got no answer at all, and the invoice is read after a wait. `lost`: neither the tap nor a status read got an answer, so nobody knows whether it went out. `none` is what Revisar says if a later read finds no send. */
export type ReviewView =
  | { kind: "idle" }
  | { kind: "checking" | "certificate" | "numbers" | "conflict" | "failed" }
  | { kind: "fields" | "issuer"; errors: Record<string, string> }
  | { kind: "ready"; copy: PrintedInvoice; notice: ReviewNotice | null; tappable: boolean }
  | { kind: "issuing"; copy: PrintedInvoice; notice: null; unanswered: boolean }
  | { kind: "lost"; copy: PrintedInvoice; none: NotSent; reading: boolean; failed: boolean };
export type OpenReview = Exclude<ReviewView, { kind: "idle" }>;
type Reviewed = Pick<ListedInvoice, "id" | "version" | "data" | "issuance">;
type Calls = {
  review: (id: string, version: number, signal: AbortSignal) => Promise<InvoiceReview>;
  issue: (id: string, version: number, digest: string, signal: AbortSignal) => Promise<{ invoice: SavedInvoice; reference?: string }>;
  read: (id: string, signal: AbortSignal) => Promise<SavedInvoice>;
  onSent: (record: SavedInvoice) => void;
  /** The invoice as the server holds it after a tap that sent nothing. */
  onKept: (record: SavedInvoice) => void;
  onRead: (record: SavedInvoice) => void;
  onRefused: (refusal: Extract<Refusal, "sent" | "totals" | "access" | "off">, record: Reviewed) => void;
};
const NONE: Record<string, string> = {};

/** `issue` runs only from a `ready` that is `tappable`, with the version and the digest of that review. While a tap has no answer, nothing here offers another. */
export function useInvoiceReview(calls: Calls, clock: Clock = systemClock) {
  const [view, setView] = useState<ReviewView>({ kind: "idle" }), [tapUnanswered, setTapUnanswered] = useState(false), [presses, setPresses] = useState(0);
  // The reasons of the last review stay on their fields after the person leaves Revisar to fix them.
  const [fieldErrors, setFieldErrors] = useState(NONE);
  const shown = useRef(view), live = useRef(calls), run = useRef<AbortController | null>(null), pressedWhileOff = useRef(false);
  // `resaved`: who found the totals old, while the same data is saved once more.
  const asked = useRef<Reviewed | null>(null), target = useRef<{ record: Reviewed; digest: string } | null>(null), resaved = useRef<"review" | "tap" | null>(null);
  useEffect(() => { live.current = calls; });
  useEffect(() => () => run.current?.abort(), []);
  const show = (next: ReviewView) => { shown.current = next; setView(next); };
  /** The only way to offer Emitir: it shows first, and counts a tap later. */
  const offer = (copy: PrintedInvoice, notice: ReviewNotice | null) => show({ kind: "ready", copy, notice, tappable: false });
  const begin = () => { run.current?.abort(); return run.current = new AbortController(); };
  const refuse = (error: unknown, record: Reviewed, by: "review" | "tap" = "review"): boolean => {
    const named = refusalOf(error), refusal = named === "totals" && resaved.current ? "conflict" : named;
    if (refusal === "fields" || refusal === "issuer") {
      const errors = error instanceof InvoiceProblem ? error.fieldErrors : NONE;
      if (refusal === "fields") setFieldErrors(errors);
      show({ kind: refusal, errors });
    } else if (refusal === "certificate" || refusal === "numbers" || refusal === "conflict") show({ kind: refusal });
    else if (refusal === "sent" || refusal === "totals" || refusal === "access" || refusal === "off") { resaved.current = refusal === "totals" ? by : null; show({ kind: refusal === "totals" ? "checking" : "idle" }); live.current.onRefused(refusal, record); }
    else return false;
    return true;
  };
  /** Why the last send of a saved draft did not go out, if it had one. */
  const lastTry = (record: Reviewed): ReviewNotice | null => record.issuance && { diagnostic: record.issuance.diagnostic };
  /** `unseen`: the person has not seen this version yet, so a newer one takes its place once without words. */
  const start = async (record: Reviewed, notice: ReviewNotice | null = null, unseen = false) => {
    const abort = begin();
    asked.current = record; target.current = null; setFieldErrors(NONE); show({ kind: "checking" });
    try {
      const answer = await live.current.review(record.id, record.version, abort.signal);
      if (abort.signal.aborted) return;
      // Totals that the tap found old were saved again, so the copy can have another total and says that it changed.
      const told = notice ?? (resaved.current === "tap" ? "changed" : null);
      target.current = { record, digest: answer.digest }; resaved.current = null;
      offer(answer.representation, told);
    } catch (error) {
      if (abort.signal.aborted) return;
      if (unseen && refusalOf(error) === "conflict") void reload(true);
      else if (!refuse(error, record)) show({ kind: "failed" });
    }
  };
  /** `before` is the send that was there at the review. While the invoice still holds that one, this tap left none, which the stage does not say. */
  const settle = (record: SavedInvoice, before: Reviewed["issuance"], copy: PrintedInvoice, none: NotSent) => {
    const now = record.issuance, mine = now !== null && !(before && now.state === before.state && now.number === before.number);
    if (mine && countedSend(record)) { show({ kind: "idle" }); live.current.onSent(record); return; }
    live.current.onKept(record);
    offer(copy, mine ? { diagnostic: now.diagnostic, reference: none.reference } : none);
  };
  const readOutcome = async (at: Reviewed, copy: PrintedInvoice, none: NotSent, byPerson: boolean) => {
    const abort = begin();
    if (byPerson) show({ kind: "lost", copy, none, reading: true, failed: false });
    try {
      const record = await live.current.read(at.id, abort.signal);
      if (abort.signal.aborted) return;
      settle(record, at.issuance, copy, none);
    } catch (error) { if (!abort.signal.aborted && !refuse(error, at)) show({ kind: "lost", copy, none, reading: false, failed: byPerson }); }
  };
  const restart = () => { const now = shown.current; if (now.kind === "ready" && !now.tappable) setPresses(count => count + 1); };
  const press = () => { const now = shown.current; pressedWhileOff.current = now.kind !== "ready" || !now.tappable; restart(); };
  const issue = async (byPointer = false) => {
    const at = target.current, ready = shown.current, early = byPointer && pressedWhileOff.current;
    pressedWhileOff.current = false;
    if (!at || ready.kind !== "ready" || !ready.tappable || early) { restart(); return; }
    const abort = begin();
    show({ kind: "issuing", copy: ready.copy, notice: null, unanswered: false });
    try {
      const answer = await live.current.issue(at.record.id, at.record.version, at.digest, abort.signal);
      if (!abort.signal.aborted) settle(answer.invoice, null, ready.copy, { diagnostic: undefined, reference: answer.reference });
    } catch (error) {
      if (abort.signal.aborted) return;
      const refusal = refusalOf(error);
      if (refusal === "changed") void start(at.record, "changed");
      else if (refuse(error, at.record, "tap")) return;
      // A refusal that has no name here can come after the send, so the invoice is read at once. With no answer at all the server can still be recording the send, so that read waits.
      else if (refusal !== "unanswered") void readOutcome(at.record, ready.copy, { diagnostic: null, reference: referenceCode(error) }, false);
      else { setTapUnanswered(true); show({ kind: "issuing", copy: ready.copy, notice: null, unanswered: true }); }
    }
  };
  // What the view waits for on the clock, from the moment it shows or from the last press.
  const waited = useEffectEvent(() => {
    const now = shown.current, at = target.current;
    if (now.kind === "ready") show({ ...now, tappable: true });
    else if (now.kind === "issuing" && at) void readOutcome(at.record, now.copy, { diagnostic: undefined }, false);
  });
  const waits = view.kind === "ready" && !view.tappable ? SHOWN_MS : view.kind === "issuing" && view.unanswered ? UNANSWERED_MS : null;
  useEffect(() => {
    if (waits === null) return;
    const timer = clock.setTimeout(waited, waits);
    return () => clock.clearTimeout(timer);
  }, [view, waits, clock, presses]);
  const reload = async (unseen = false) => {
    const at = asked.current;
    if (!at) return;
    const abort = begin();
    show({ kind: "checking" });
    try {
      const record = await live.current.read(at.id, abort.signal);
      if (abort.signal.aborted) return;
      resaved.current = null; live.current.onRead(record);
      void start(record, unseen ? lastTry(record) : null);
    } catch (error) { if (!abort.signal.aborted && !refuse(error, at)) show({ kind: "failed" }); }
  };
  const leave = () => { run.current?.abort(); target.current = null; resaved.current = null; show({ kind: "idle" }); };
  return {
    /** `tapUnanswered`: a tap of this editor got no answer at all. */
    view, fieldErrors, tapUnanswered, start, press, issue, leave,
    /** A draft of the list: nobody has seen it yet. */
    open: (record: Reviewed) => start(record, lastTry(record), true),
    reload: () => reload(),
    awaitSave: () => { run.current?.abort(); target.current = null; setFieldErrors(NONE); show({ kind: "checking" }); },
    check: () => { const lost = shown.current, at = target.current; if (at && lost.kind === "lost" && !lost.reading) void readOutcome(at.record, lost.copy, lost.none, true); },
    clear: () => { leave(); asked.current = null; setFieldErrors(NONE); setTapUnanswered(false); },
  };
}
