"use client";

import { useEffect, useRef, useState } from "react";
import { InvoiceProblem, type InvoiceReview, type PrintedInvoice, type SavedInvoice } from "@/lib/business-invoices-api";
import { referenceCode } from "@/lib/failure-screen";
import { refusalOf, type Refusal } from "./invoice-words";

type NotSent = { diagnostic: string | null | undefined; reference?: string };
export type ReviewNotice = "changed" | NotSent;
/** `lost`: neither the tap nor a status read got an answer, so nobody knows whether it went out. `none` is what Revisar says if a later read finds no send. */
export type ReviewView =
  | { kind: "idle" }
  | { kind: "checking" | "certificate" | "numbers" | "conflict" | "failed" }
  | { kind: "fields" | "issuer"; errors: Record<string, string> }
  | { kind: "ready" | "issuing"; copy: PrintedInvoice; notice: ReviewNotice | null }
  | { kind: "lost"; copy: PrintedInvoice; none: NotSent; reading: boolean; failed: boolean };
export type OpenReview = Exclude<ReviewView, { kind: "idle" }>;
type Reviewed = Pick<SavedInvoice, "id" | "version" | "data" | "issuance">;
type Calls = {
  review: (id: string, version: number, signal: AbortSignal) => Promise<InvoiceReview>;
  issue: (id: string, version: number, digest: string, signal: AbortSignal) => Promise<{ invoice: SavedInvoice; reference?: string }>;
  read: (id: string, signal: AbortSignal) => Promise<SavedInvoice>;
  onSent: (record: SavedInvoice) => void;
  onRead: (record: SavedInvoice) => void;
  onRefused: (refusal: Extract<Refusal, "sent" | "totals" | "access" | "off">, record: Reviewed) => void;
};
const NONE: Record<string, string> = {};

/** `issue` runs only from `ready`, with the version and the digest of that review. While a tap has no answer, nothing here offers another. */
export function useInvoiceReview(calls: Calls) {
  const [view, setView] = useState<ReviewView>({ kind: "idle" });
  // The reasons of the last review stay on their fields after the person leaves Revisar to fix them.
  const [fieldErrors, setFieldErrors] = useState(NONE);
  const shown = useRef(view), live = useRef(calls), run = useRef<AbortController | null>(null);
  const asked = useRef<Reviewed | null>(null), target = useRef<{ record: Reviewed; digest: string } | null>(null), resaved = useRef(false);
  useEffect(() => { live.current = calls; });
  useEffect(() => () => run.current?.abort(), []);
  const show = (next: ReviewView) => { shown.current = next; setView(next); };
  const begin = () => { run.current?.abort(); return run.current = new AbortController(); };
  const refuse = (error: unknown, record: Reviewed): boolean => {
    const named = refusalOf(error), refusal = named === "totals" && resaved.current ? "conflict" : named;
    if (refusal === "fields" || refusal === "issuer") {
      const errors = error instanceof InvoiceProblem ? error.fieldErrors : NONE;
      if (refusal === "fields") setFieldErrors(errors);
      show({ kind: refusal, errors });
    } else if (refusal === "certificate" || refusal === "numbers" || refusal === "conflict") show({ kind: refusal });
    else if (refusal === "sent" || refusal === "totals" || refusal === "access" || refusal === "off") { resaved.current = refusal === "totals"; show({ kind: refusal === "totals" ? "checking" : "idle" }); live.current.onRefused(refusal, record); }
    else return false;
    return true;
  };
  const start = async (record: Reviewed, notice: ReviewNotice | null = null) => {
    const abort = begin();
    asked.current = record; target.current = null; setFieldErrors(NONE); show({ kind: "checking" });
    try {
      const answer = await live.current.review(record.id, record.version, abort.signal);
      if (abort.signal.aborted) return;
      target.current = { record, digest: answer.digest }; resaved.current = false;
      show({ kind: "ready", copy: answer.representation, notice });
    } catch (error) { if (!abort.signal.aborted && !refuse(error, record)) show({ kind: "failed" }); }
  };
  /** `attempt` is the send this tap left, which can be none while the record holds an older one. */
  const settle = (record: SavedInvoice, attempt: SavedInvoice["issuance"], copy: PrintedInvoice, none: NotSent) => {
    if (attempt && attempt.state !== "not_sent") { show({ kind: "idle" }); live.current.onSent(record); return; }
    show({ kind: "ready", copy, notice: attempt ? { diagnostic: attempt.diagnostic, reference: none.reference } : none });
  };
  /** A send that was there at the review is not this tap's. */
  const readOutcome = async (at: Reviewed, copy: PrintedInvoice, none: NotSent, byPerson: boolean) => {
    const abort = begin();
    if (byPerson) show({ kind: "lost", copy, none, reading: true, failed: false });
    try {
      const record = await live.current.read(at.id, abort.signal);
      if (abort.signal.aborted) return;
      const now = record.issuance, before = at.issuance;
      settle(record, now && before && now.state === before.state && now.number === before.number ? null : now, copy, none);
    } catch (error) { if (!abort.signal.aborted && !refuse(error, at)) show({ kind: "lost", copy, none, reading: false, failed: byPerson }); }
  };
  const issue = async () => {
    const at = target.current, ready = shown.current;
    if (!at || ready.kind !== "ready") return;
    const abort = begin();
    show({ kind: "issuing", copy: ready.copy, notice: null });
    try {
      const answer = await live.current.issue(at.record.id, at.record.version, at.digest, abort.signal);
      if (!abort.signal.aborted) settle(answer.invoice, answer.invoice.issuance, ready.copy, { diagnostic: undefined, reference: answer.reference });
    } catch (error) {
      if (abort.signal.aborted) return;
      const refusal = refusalOf(error);
      if (refusal === "changed") void start(at.record, "changed");
      // A refusal that has no name here can come after the send, so the invoice is read as when no answer comes.
      else if (!refuse(error, at.record)) void readOutcome(at.record, ready.copy, refusal === "unanswered" ? { diagnostic: undefined } : { diagnostic: null, reference: referenceCode(error) }, false);
    }
  };
  const reload = async () => {
    const at = asked.current;
    if (!at) return;
    const abort = begin();
    show({ kind: "checking" });
    try {
      const record = await live.current.read(at.id, abort.signal);
      if (abort.signal.aborted) return;
      resaved.current = false; live.current.onRead(record);
      void start(record);
    } catch (error) { if (!abort.signal.aborted && !refuse(error, at)) show({ kind: "failed" }); }
  };
  const leave = () => { run.current?.abort(); target.current = null; resaved.current = false; show({ kind: "idle" }); };
  return {
    view, fieldErrors, start, issue, reload, leave,
    awaitSave: () => { run.current?.abort(); target.current = null; setFieldErrors(NONE); show({ kind: "checking" }); },
    check: () => { const lost = shown.current, at = target.current; if (at && lost.kind === "lost" && !lost.reading) void readOutcome(at.record, lost.copy, lost.none, true); },
    clear: () => { leave(); asked.current = null; setFieldErrors(NONE); },
  };
}
