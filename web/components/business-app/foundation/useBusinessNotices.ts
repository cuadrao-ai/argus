"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { getBusinessNotices, markBusinessNoticesRead, type BusinessNotice } from "@/lib/business-notifications";
import { listenForNoticeNudges, nudgeClient, onNoticesChanged, type NudgeClient } from "@/lib/notice-nudges";

export type NoticesLoad = "loading" | "ready" | "failed";
export type BusinessNotices = {
  load: NoticesLoad;
  items: readonly BusinessNotice[];
  /** Goes up each time a later answer brings an unread notice the earlier ones did not hold. */
  arrivals: number;
  refresh: () => void;
  retry: () => void;
  markRead: (ids: readonly string[]) => void;
  remove: (id: string) => void;
};

/** The reads in flight, one at a time. `again`: the notices changed after the last one left. `stale`: a row was taken out here after it left. */
type Reading = { controller: AbortController; again: boolean; stale: boolean };

/**
 * The person's notices as the server lists them, read on events and never on a timer. The list
 * never follows the chosen Business. A read in flight answers a return to the page. A change
 * needs a read that leaves after it, so many changes during one read ask for exactly one more.
 * With `person` it owns that person's topic while the tab is on screen.
 */
export function useBusinessNotices(enabled: boolean, person: string | null = null, signInClient: () => NudgeClient | null = nudgeClient): BusinessNotices {
  const [state, setState] = useState<{ load: NoticesLoad; items: readonly BusinessNotice[] }>({ load: "loading", items: [] });
  const [arrivals, setArrivals] = useState(0);
  // The server answered that there is no bell: nothing asks or listens again until the person retries or the page loads.
  const [gone, setGone] = useState(false);
  const known = useRef<ReadonlySet<string> | null>(null);
  // Readings sent to the server: an answer that left before one of them landed must not turn it unread again.
  const sent = useRef(new Set<string>());
  const reading = useRef<Reading | null>(null);
  const ask = useCallback((changed: boolean) => {
    if (reading.current) {
      reading.current.again ||= changed;
      return;
    }
    const mine: Reading = { controller: new AbortController(), again: false, stale: false };
    reading.current = mine;
    const show = (answer: { items: BusinessNotice[] } | { error: unknown }) => {
      if ("error" in answer) {
        // A failed read keeps the last list and dot. With no list yet, the panel says so.
        setState((last) => (last.load === "ready" ? last : { load: "failed", items: [] }));
        return;
      }
      const before = known.current;
      if (before && answer.items.some((item) => item.unread && !before.has(item.id))) setArrivals((value) => value + 1);
      known.current = new Set(answer.items.map((item) => item.id));
      setState({ load: "ready", items: answer.items.map((item) => (sent.current.has(item.id) ? { ...item, unread: false } : item)) });
    };
    void (async () => {
      for (;;) {
        mine.again = false;
        mine.stale = false;
        const answer = await getBusinessNotices(mine.controller.signal).then((items) => ({ items }), (error: unknown) => ({ error }));
        if (reading.current !== mine) return;
        const noBell = "error" in answer && (answer.error as { status?: unknown } | null)?.status === 404;
        const more = mine.again && !noBell;
        if (!more) reading.current = null;
        if (noBell) setGone(true);
        if (!mine.stale) show(answer);
        if (!more) return;
      }
    })();
  }, []);
  const listening = enabled && !gone;
  useEffect(() => {
    if (!listening) return undefined;
    ask(false);
    const back = () => { if (document.visibilityState === "visible") ask(false); };
    document.addEventListener("visibilitychange", back);
    window.addEventListener("focus", back);
    window.addEventListener("online", back);
    const stop = onNoticesChanged(() => ask(true));
    return () => {
      document.removeEventListener("visibilitychange", back);
      window.removeEventListener("focus", back);
      window.removeEventListener("online", back);
      stop();
      reading.current?.controller.abort();
      reading.current = null;
    };
  }, [listening, ask]);
  useEffect(() => {
    const client = listening && person ? signInClient() : null;
    if (!client || !person) return undefined;
    let leave: (() => void) | null = null;
    const follow = () => {
      if (document.visibilityState === "hidden") { leave?.(); leave = null; }
      else leave ??= listenForNoticeNudges(client, person);
    };
    follow();
    document.addEventListener("visibilitychange", follow);
    return () => {
      document.removeEventListener("visibilitychange", follow);
      leave?.();
    };
  }, [listening, person, signInClient]);
  const refresh = useCallback(() => ask(false), [ask]);
  const retry = useCallback(() => {
    setState({ load: "loading", items: [] });
    setGone(false);
    ask(false);
  }, [ask]);
  const markRead = useCallback((ids: readonly string[]) => {
    setState((current) => ({ ...current, items: current.items.map((item) => (ids.includes(item.id) ? { ...item, unread: false } : item)) }));
    ids.forEach((id) => sent.current.add(id));
    // The server owns what was read: if this does not reach it, its next answer lists them unread again.
    markBusinessNoticesRead(ids).catch(() => ids.forEach((id) => sent.current.delete(id)));
  }, []);
  const remove = useCallback((id: string) => {
    // A read that left before this still lists the row: its answer is dropped and the list asked again.
    if (reading.current) {
      reading.current.again = true;
      reading.current.stale = true;
    }
    setState((current) => ({ ...current, items: current.items.filter((item) => item.id !== id) }));
  }, []);
  return { ...state, arrivals, refresh, retry, markRead, remove };
}
