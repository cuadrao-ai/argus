"use client";

import { useCallback, useEffect, useRef } from "react";

/** How far the Business's lists have moved: the changes the workspace counted, and the version it holds. */
type ListMark = { changes: number; version: string | null };

/**
 * How a screen that reads its own rows (Todos, Registros, the open record) follows the workspace's lists. A read
 * stands for the lists as they were when it began: a change counted while it was out may be missing from its answer,
 * so only a later read covers that change. An answer that names the version the workspace holds covers it too.
 */
export function useListFollow(lists: { listChanges?: number; listVersion?: string | null }) {
  const now: ListMark = { changes: lists.listChanges ?? 0, version: lists.listVersion ?? null };
  const latest = useRef(now);
  // The screen's first read begins as it mounts.
  const shown = useRef<ListMark>({ changes: now.changes, version: null });
  useEffect(() => { latest.current = now; });
  /** Call as a read begins; call what it returns once that read's rows are on screen, with the version its answer named. */
  const begin = useCallback(() => {
    const { changes } = latest.current;
    return (version: string | null = null) => { shown.current = { changes, version }; };
  }, []);
  /** Whether the rows on screen may miss a change the workspace counted. */
  const owed = useCallback(() => {
    const rows = shown.current;
    const held = latest.current;
    return rows.changes !== held.changes && (rows.version === null || rows.version !== held.version);
  }, []);
  return { begin, owed };
}
