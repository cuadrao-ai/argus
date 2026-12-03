"use client";

import { useEffect, useRef } from "react";
import type { ReceiptActivityCounts, ReceiptSummary } from "@/lib/business-api";
import type { BusinessDataSource } from "./business-data";

export const RECEIPT_DISCOVERY_MS = 15000;
export const RECEIPT_READING_MS = 5000;
const MAX_REFRESH_DELAY_MS = 60000;
/** The server's clock may run behind the browser's, so the check at a named moment waits this long past it. */
const DUE_MARGIN_MS = 1000;
type PollClock = (fn: () => void, ms: number) => () => void;
const realClock: PollClock = (fn, ms) => { const timer = setTimeout(fn, ms); return () => clearTimeout(timer); };
type Page = { items: ReceiptSummary[]; activity: ReceiptActivityCounts | null; version?: string | null; due_at?: string | null };
type Lists = { inbox: ReceiptSummary[] | null; receiptActivity?: ReceiptActivityCounts | null; listVersion?: string | null; listDueAt?: string | null; listChanges?: number; listChecks?: number };

/**
 * The workspace takes lists with the version they came with. A version other than the one it held counts as a change,
 * also when the workspace's own read brought it: a screen that read its own rows before then may not show it.
 */
export function withLists<Held extends Lists>(held: Held, page: Page, moved = (page.version ?? null) !== (held.listVersion ?? null)): Held {
  return { ...held, inbox: page.items, receiptActivity: page.activity, listVersion: page.version ?? null, listDueAt: page.due_at ?? null, listChanges: (held.listChanges ?? 0) + (moved ? 1 : 0) };
}

export function afterListCheck<Held extends Lists>(held: Held, page: Page | null): Held {
  const checked = { ...held, listChecks: (held.listChecks ?? 0) + 1 };
  // The server answers a check with lists only when they moved from the version it was sent.
  return page ? withLists(checked, page, true) : checked;
}

export function afterVersionCheck<Held extends Lists>(held: Held, page: Page | null): Held {
  return { ...afterListCheck(held, page), inbox: held.inbox, receiptActivity: held.receiptActivity };
}

/**
 * The one change check for the Business's lists. Each check names the version
 * the screen holds (`known`) and `onRefresh` gets the page, or null when the
 * server says nothing changed. A reload (`epoch`) drops a check in flight: the
 * reload asked later, so its answer is the one to show. A save (`nudge`) checks
 * at once, in every mode, and drops a check in flight: that one began before
 * the save, so it may not show it. The save's check is owed until one answers:
 * a schedule that starts over first asks it again at once.
 */
export function useReceiptInboxRefresh({ source, active, reading, businessKey, known = null, due = null, epoch = 0, nudge = 0, onRefresh, clock = realClock }: {
  source: BusinessDataSource; active: boolean; reading: boolean; businessKey: string | null;
  known?: string | null; due?: string | null; epoch?: number; nudge?: number;
  onRefresh: (page: Page | null) => void; clock?: PollClock;
}) {
  const latest = useRef(onRefresh);
  const held = useRef(known);
  const failures = useRef(0);
  const checkNow = useRef(() => {});
  const owed = useRef(false);
  // A minified build inlines the default clock into the parameter, so it is new on every render: the schedule must not restart on it.
  const timer = useRef(clock);
  useEffect(() => { latest.current = onRefresh; held.current = known; timer.current = clock; });
  useEffect(() => { failures.current = 0; }, [businessKey]);
  useEffect(() => {
    const live = source.mode === "live";
    let current = true;
    let cancel = () => {};
    let request: AbortController | null = null;
    const eligible = active || reading;
    const visible = () => document.visibilityState !== "hidden";
    const dueAt = due === null ? Number.NaN : Date.parse(due) + DUE_MARGIN_MS;
    const schedule = () => {
      cancel();
      const interval = reading ? RECEIPT_READING_MS : RECEIPT_DISCOVERY_MS;
      const wait = Math.min(interval * 2 ** failures.current, MAX_REFRESH_DELAY_MS);
      const untilDue = dueAt - Date.now();
      if (live && current && visible() && eligible) cancel = timer.current(() => void refresh(), untilDue >= 0 ? Math.min(wait, untilDue) : wait);
    };
    const refresh = async () => {
      if (!current || !visible() || request) return;
      const controller = new AbortController();
      request = controller;
      try {
        const page = source.receiptChanges ? await source.receiptChanges(held.current, controller.signal)
          : source.receiptPage ? await source.receiptPage("inbox", controller.signal) : { items: await source.receipts("inbox"), activity: null };
        if (current && !controller.signal.aborted) {
          failures.current = 0;
          owed.current = false;
          latest.current(page);
        }
      } catch {
        // Keep the last server projection; cancellation is not a failed refresh.
        if (current && !controller.signal.aborted) failures.current++;
      }
      finally { if (request === controller) request = null; schedule(); }
    };
    checkNow.current = () => {
      owed.current = true;
      request?.abort();
      request = null;
      cancel();
      void refresh();
    };
    if (owed.current) void refresh();
    if (!live) return () => { current = false; request?.abort(); };
    const wake = () => {
      cancel();
      if (!visible()) { request?.abort(); return; }
      if (eligible) void refresh();
    };
    window.addEventListener("focus", wake);
    document.addEventListener("visibilitychange", wake);
    if (!owed.current) schedule();
    return () => {
      current = false;
      cancel();
      request?.abort();
      window.removeEventListener("focus", wake);
      document.removeEventListener("visibilitychange", wake);
    };
  }, [source, active, reading, businessKey, epoch, due]);
  useEffect(() => { if (nudge) checkNow.current(); }, [nudge]);
}
