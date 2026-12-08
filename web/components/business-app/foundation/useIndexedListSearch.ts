"use client";

import { useEffect, useEffectEvent, useState, useSyncExternalStore } from "react";
import { businessSelectionRevision, subscribeChosenGrant } from "@/lib/business-grant";
import type { IndexedList } from "@/lib/business-search-api";
import { sameSearchScope, searchAfterPause } from "@/lib/search-request";
import { loadFailure, type LoadFailure } from "../bandeja-sources";
import type { BusinessDataSource } from "../business-data";

type Answer = { scope: string; key: string } & ({ ids: ReadonlySet<string> | null } | { failure: LoadFailure });
const NONE: ReadonlySet<string> = new Set<string>();

/** List filters receive their matching IDs from the same search index as the palette. */
export function useIndexedListSearch(source: BusinessDataSource, list: IndexedList, query: string, version: string | number | null | undefined, revision: number) {
  const q = query.trim();
  const live = source.mode === "live";
  const selection = useSyncExternalStore(subscribeChosenGrant, businessSelectionRevision, businessSelectionRevision);
  const scope = JSON.stringify([list, source.mode, live ? selection : null]);
  const [attempt, retry] = useState(0);
  const key = JSON.stringify([q, version, revision, attempt]);
  const available = Boolean(source.searchListMatches);
  const fullList = live && available && !q;
  const [answer, setAnswer] = useState<Answer | null>(() => fullList ? { scope, key, ids: null } : null);
  if (fullList && (answer?.scope !== scope || !("ids" in answer) || answer.ids !== null)) {
    setAnswer({ scope, key, ids: null });
  } else if (live && answer && (!available || answer.scope !== scope)) {
    setAnswer(null);
  }
  // The preview source wraps its methods. A new wrapper is not a new query.
  const read = useEffectEvent((list: IndexedList, q: string, signal: AbortSignal) => source.searchListMatches!(list, q, signal));
  useEffect(() => {
    if (!q || !available) return;
    const controller = new AbortController();
    const request = live ? searchAfterPause(controller.signal, signal => read(list, q, signal)) : read(list, q, controller.signal);
    void request.then(
      result => {
        if (!controller.signal.aborted) {
          setAnswer({ scope, key, ids: new Set(Object.entries(result).flatMap(([kind, ids]) => ids.map(id => `${kind}:${id}`))) });
        }
      },
      error => { if (!controller.signal.aborted) setAnswer({ scope, key, failure: loadFailure(error) }); },
    );
    return () => controller.abort();
  }, [key, scope, list, available, live, q]);
  const previous = sameSearchScope(scope, answer?.scope) ? answer : null;
  const current = previous?.key === key ? previous : null;
  const retained = live && available && previous && "ids" in previous ? previous.ids : undefined;
  const shown = current ? "ids" in current ? current.ids : NONE : retained === undefined ? NONE : retained;
  return {
    ids: q ? shown : null,
    pending: Boolean(q && available && !current && retained === undefined),
    failure: q && current && "failure" in current ? current.failure : undefined,
    retry: () => retry(value => value + 1),
    reset: () => { if (!live) setAnswer(null); },
  };
}
