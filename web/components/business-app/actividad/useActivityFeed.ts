"use client";

import { useEffect, useState } from "react";
import { profileAppearanceChanged } from "@/lib/account-profile";
import { getBusinessActivity, type BusinessActivityItem, type BusinessActivityPage } from "@/lib/business-activity-api";
import { referenceCode } from "@/lib/failure-screen";
import { useBusinessCache } from "../read-cache-context";

type Feed = { key: string; status: "ready" | "error"; items: BusinessActivityItem[]; next: string | null; more: "idle" | "loading" | "error"; reference?: string; moreReference?: string };

/**
 * The live Actividad history: the first page per Business (and per retry), then "Cargar más" on next_cursor. A failed
 * first page and a failed next page each keep a reference to show (the server's request id, else a generated one);
 * a failed next page keeps the rows already shown.
 */
export function useActivityFeed(enabled: boolean, businessId: string | null) {
  const [attempt, setAttempt] = useState(0);
  const key = `${businessId ?? "none"}:${attempt}`;
  const [feed, setFeed] = useState<Feed | null>(null);
  const cache = useBusinessCache(getBusinessActivity);
  const kept = enabled && businessId ? cache.kept<BusinessActivityPage>(["activity"]) : undefined;
  useEffect(() => {
    // Wait for the Business: its first page is read once, for the Business it belongs to.
    if (!enabled || !businessId) return;
    const controller = new AbortController();
    const keep = cache.begin<BusinessActivityPage>(["activity"]);
    getBusinessActivity(null, controller.signal).then(
      (page) => { if (!controller.signal.aborted) { keep(page); setFeed({ key, status: "ready", items: page.items, next: page.next_cursor, more: "idle" }); } },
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
  }, [enabled, businessId, key, cache]);
  const current: Feed | null = feed?.key === key ? feed : kept ? { key, status: "ready", items: kept.items, next: kept.next_cursor, more: "idle" } : null;
  const loadMore = () => {
    if (!current?.next || current.more === "loading") return;
    const cursor = current.next;
    setFeed({ ...current, more: "loading" });
    getBusinessActivity(cursor).then(
      (page) => setFeed((state) => (state?.key === key && state.next === cursor ? { ...state, items: [...state.items, ...page.items], next: page.next_cursor, more: "idle" } : state)),
      (error) => setFeed((state) => (state?.key === key ? { ...state, more: "error", moreReference: referenceCode(error) } : state)),
    );
  };
  return {
    status: current?.status ?? "loading",
    items: current?.items ?? [],
    next: current?.next ?? null,
    more: current?.more ?? "idle",
    reference: current?.reference,
    moreReference: current?.moreReference,
    retry: () => setAttempt((value) => value + 1),
    loadMore,
  } as const;
}
