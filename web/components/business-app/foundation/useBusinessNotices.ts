"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { getBusinessNotices, markBusinessNoticesRead, type BusinessNotice } from "@/lib/business-notifications";
import { listenForNoticeNudges, nudgeClient, onNoticesChanged, type NudgeClient } from "@/lib/notice-nudges";
import { signalReads, type SignalReads } from "@/lib/signal-reads";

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

/**
 * The person's notices as the server lists them, read on events and never on a timer. The list
 * never follows the chosen Business. With `person` it owns that person's topic while the tab is on screen.
 */
export function useBusinessNotices(enabled: boolean, person: string | null = null, signInClient: () => NudgeClient | null = nudgeClient): BusinessNotices {
  const [state, setState] = useState<{ load: NoticesLoad; items: readonly BusinessNotice[] }>({ load: "loading", items: [] });
  const [arrivals, setArrivals] = useState(0);
  // The server answered that there is no bell: nothing asks or listens again until the person retries or the page loads.
  const [gone, setGone] = useState(false);
  const known = useRef<ReadonlySet<string> | null>(null);
  // Readings sent to the server: an answer that left before one of them landed must not turn it unread again.
  const sent = useRef(new Set<string>());
  const reads = useRef<SignalReads | null>(null);
  const listening = enabled && !gone;
  useEffect(() => {
    if (!listening) return undefined;
    const mine = reads.current ??= signalReads(getBusinessNotices, {
      land: (items) => {
        const before = known.current;
        if (before && items.some((item) => item.unread && !before.has(item.id))) setArrivals((value) => value + 1);
        known.current = new Set(items.map((item) => item.id));
        setState({ load: "ready", items: items.map((item) => (sent.current.has(item.id) ? { ...item, unread: false } : item)) });
      },
      fail: (error, speaks) => {
        if ((error as { status?: unknown } | null)?.status === 404) {
          setGone(true);
          reads.current?.stop();
        }
        // A failed read keeps the last list and dot. With no list yet, the panel says so.
        if (speaks) setState({ load: "failed", items: [] });
      },
    });
    mine.look();
    const back = () => { if (document.visibilityState === "visible") mine.look(); };
    document.addEventListener("visibilitychange", back);
    window.addEventListener("focus", back);
    window.addEventListener("online", back);
    const stop = onNoticesChanged(mine.changed);
    return () => {
      document.removeEventListener("visibilitychange", back);
      window.removeEventListener("focus", back);
      window.removeEventListener("online", back);
      stop();
      mine.stop();
    };
  }, [listening]);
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
  const refresh = useCallback(() => reads.current?.look(), []);
  const retry = useCallback(() => {
    setState({ load: "loading", items: [] });
    setGone(false);
    reads.current?.ask();
  }, []);
  const markRead = useCallback((ids: readonly string[]) => {
    setState((current) => ({ ...current, items: current.items.map((item) => (ids.includes(item.id) ? { ...item, unread: false } : item)) }));
    ids.forEach((id) => sent.current.add(id));
    // The server owns what was read: if this does not reach it, its next answer lists them unread again.
    markBusinessNoticesRead(ids).catch(() => ids.forEach((id) => sent.current.delete(id)));
  }, []);
  const remove = useCallback((id: string) => {
    // A read that left before this still lists the row.
    reads.current?.overtake();
    setState((current) => ({ ...current, items: current.items.filter((item) => item.id !== id) }));
  }, []);
  return { ...state, arrivals, refresh, retry, markRead, remove };
}
