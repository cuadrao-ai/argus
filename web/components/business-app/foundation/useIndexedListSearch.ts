"use client";

import { useEffect, useState } from "react";
import type { IndexedList } from "@/lib/business-search-api";
import { loadFailure, type LoadFailure } from "../bandeja-sources";
import type { BusinessDataSource } from "../business-data";

type Answer = { key: string; ids?: ReadonlySet<string>; failure?: LoadFailure };
const NONE: ReadonlySet<string> = new Set<string>();

/** List filters receive their matching IDs from the same search index as the palette. */
export function useIndexedListSearch(source: BusinessDataSource, list: IndexedList, query: string, version: string | number | null | undefined, revision: number) {
  const q = query.trim();
  const [attempt, retry] = useState(0);
  const [answer, setAnswer] = useState<Answer | null>(null);
  const key = JSON.stringify([q, version, revision, attempt]);
  const read = source.searchListMatches;
  useEffect(() => {
    if (!q || !read) return;
    const controller = new AbortController();
    void read(list, q, controller.signal).then(
      result => {
        if (!controller.signal.aborted) {
          setAnswer({ key, ids: new Set(Object.entries(result).flatMap(([kind, ids]) => ids.map(id => `${kind}:${id}`))) });
        }
      },
      error => { if (!controller.signal.aborted) setAnswer({ key, failure: loadFailure(error) }); },
    );
    return () => controller.abort();
  }, [key, list, q, read]);
  const current = answer?.key === key ? answer : null;
  return {
    ids: q ? current?.ids ?? NONE : null,
    pending: Boolean(q && read && !current),
    failure: q ? current?.failure : undefined,
    retry: () => retry(value => value + 1),
    reset: () => setAnswer(null),
  };
}
