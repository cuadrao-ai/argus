"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { profileAppearanceChanged } from "@/lib/account-profile";
import { getBusinessActivity, type BusinessActivityItem, type BusinessActivityPage, type BusinessActivityQuery } from "@/lib/business-activity-api";
import { referenceCode } from "@/lib/failure-screen";
import { useBusinessCache } from "../read-cache-context";

type Feed = { key: string; status: "ready" | "error"; items: BusinessActivityItem[]; next: string | null; more: "idle" | "loading" | "error"; reference?: string; moreReference?: string };

/**
 * The live Actividad history: the first page per Business (and per retry), then load near the end via next_cursor. A failed
 * first page and a failed next page each keep a reference to show (the server's request id, else a generated one);
 * a failed next page keeps the rows already shown.
 */
export function useActivityFeed(enabled: boolean, businessId: string | null, filters: BusinessActivityQuery, change: number, filtered: boolean) {
  const [attempt, setAttempt] = useState(0);
  const key = `${businessId ?? "none"}:${attempt}:${change}`;
  const [facet, setFacet] = useState<{ businessId: string; actors: NonNullable<BusinessActivityPage["actors"]> }>();
  const [feed, setFeed] = useState<Feed | null>(null);
  const requests = useRef<{ key: string; controller: AbortController; loadingMore: boolean } | null>(null);
  const cache = useBusinessCache(getBusinessActivity);
  const kept = enabled && businessId && change === 0 && attempt === 0 ? cache.kept<BusinessActivityPage>(["activity"]) : undefined;
  useEffect(() => {
    // Wait for the Business: its first page is read once, for the Business it belongs to.
    if (!enabled || !businessId) return;
    const controller = new AbortController();
    requests.current = { key, controller, loadingMore: false };
    const keep = !filtered ? cache.begin<BusinessActivityPage>(["activity"]) : null;
    getBusinessActivity(null, controller.signal, filters).then(
      (page) => {
        if (controller.signal.aborted) return;
        keep?.(page);
        if (page.actors) setFacet((previous) =>
          previous?.businessId === businessId && filtered
            ? previous
            : { businessId, actors: page.actors ?? [] },
        );
        setFeed({ key, status: "ready", items: page.items, next: page.next_cursor, more: "idle" });
      },
      (error) => { if (!controller.signal.aborted) setFeed({ key, status: "error", items: [], next: null, more: "idle", reference: referenceCode(error) }); },
    );
    const refreshAppearance = () => {
      controller.abort();
      cache.forget(["activity"]);
      setAttempt(value => value + 1);
    };
    window.addEventListener(profileAppearanceChanged, refreshAppearance);
    return () => {
      controller.abort();
      window.removeEventListener(profileAppearanceChanged, refreshAppearance);
    };
  }, [enabled, businessId, key, cache, filtered, filters]);
  const current = useMemo<Feed | null>(() => {
    if (feed?.key === key) return feed;
    return kept ? { key, status: "ready", items: kept.items, next: kept.next_cursor, more: "idle" } : null;
  }, [feed, kept, key]);
  const loadMore = useCallback(() => {
    const pending = requests.current;
    if (!current?.next || !pending || pending.key !== key || pending.loadingMore || pending.controller.signal.aborted) return;
    const cursor = current.next;
    pending.loadingMore = true;
    setFeed({ ...current, more: "loading" });
    getBusinessActivity(cursor, pending.controller.signal, filters).then(
      (page) => {
        if (!pending.controller.signal.aborted) setFeed((state) => (state?.key === key && state.next === cursor ? { ...state, items: [...state.items, ...page.items], next: page.next_cursor, more: "idle" } : state));
      },
      (error) => {
        if (!pending.controller.signal.aborted) setFeed((state) => (state?.key === key ? { ...state, more: "error", moreReference: referenceCode(error) } : state));
      },
    ).finally(() => { pending.loadingMore = false; });
  }, [current, filters, key]);
  return {
    status: current?.status ?? "loading",
    items: current?.items ?? [],
    actors: (facet?.businessId === businessId ? facet?.actors : kept?.actors) ?? [],
    next: current?.next ?? null,
    more: current?.more ?? "idle",
    reference: current?.reference,
    moreReference: current?.moreReference,
    retry: () => setAttempt((value) => value + 1),
    loadMore,
  } as const;
}
