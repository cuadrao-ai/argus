"use client";

import { useCallback, useEffect, useRef } from "react";

type ListMark = { changes: number; version: string | null; revision: number };

/**
 * How a screen that reads its own rows (Todos, Registros, the open record) follows the workspace's lists. A read
 * stands for the lists as they were when it began: a change counted while it was out may be missing from its answer,
 * so only a later read covers that change. An answer that names the version the workspace holds covers it too.
 * Reads land in the order they began: once one lands, the answer or failure of a read that began before it is older
 * than the rows on screen and is dropped.
 */
export function useListFollow(lists: { listChanges?: number; listVersion?: string | null; listChecks?: number }, revision = 0) {
  const now = { changes: lists.listChanges ?? 0, version: lists.listVersion ?? null, checks: lists.listChecks ?? 0, revision };
  const latest = useRef(now);
  // The screen's first read begins as it mounts.
  const shown = useRef<ListMark>({ changes: now.changes, version: null, revision });
  const failedAtCheck = useRef<number | null>(null);
  useEffect(() => { latest.current = now; });
  const begun = useRef(0);
  const landed = useRef(0);
  /**
   * Call as a read begins. `lands` says whether that read's rows may go on screen, with the version its answer named,
   * and notes that they did. `stale` says whether a read that began later landed first, for a read that failed.
   */
  const begin = useCallback(() => {
    const { changes, revision } = latest.current;
    const order = (begun.current += 1);
    const stale = () => order < landed.current;
    const lands = (version: string | null = null) => {
      if (stale()) return false;
      landed.current = order;
      shown.current = { changes, version, revision };
      return true;
    };
    return { lands, stale, waitForNextCheck: () => { if (!stale()) failedAtCheck.current = latest.current.checks; } };
  }, []);
  /** A failed read still owes its change, but only a new check can wake it. */
  const owed = useCallback(() => {
    const rows = shown.current;
    const held = latest.current;
    return held.checks !== failedAtCheck.current && (rows.revision !== held.revision
      || rows.changes !== held.changes && (rows.version === null || rows.version !== held.version));
  }, []);
  return { begin, owed };
}
