"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { profileAppearanceChanged } from "@/lib/account-profile";
import { getBusinessActivity, type BusinessActivityItem, type BusinessActivityPage, type BusinessActivityQuery } from "@/lib/business-activity-api";
import { keepPreviousSearchAnswer } from "@/lib/search-request";
import { referenceCode } from "@/lib/failure-screen";
import { useBusinessCache } from "../read-cache-context";

type Choices = Pick<BusinessActivityPage, "areas" | "action_groups">;
type Actor = NonNullable<BusinessActivityPage["actors"]>[number];
const pageChoices = ({ areas, action_groups }: BusinessActivityPage): Choices => ({ areas, action_groups });
type Feed = { scope: string; choices?: Choices; key: string; status: "ready" | "error"; items: BusinessActivityItem[]; next: string | null; more: "idle" | "loading" | "error"; reference?: string; moreReference?: string };

/**
 * The live Actividad history: the first page per Business (and per retry), then load near the end via next_cursor. A failed
 * first page and a failed next page each keep a reference to show (the server's request id, else a generated one);
 * a failed next page keeps the rows already shown.
 */
export function useActivityFeed(enabled: boolean, businessId: string | null, grantId: string | undefined, filters: BusinessActivityQuery, change: number, filtered: boolean) {
  const [attempt, setAttempt] = useState(0);
  const scope = `${businessId ?? "none"}:${grantId ?? "none"}`;
  const key = `${scope}:${attempt}:${change}`;
  const [facet, setFacet] = useState<{ scope: string; actors: Actor[]; known: Map<string, Actor> }>();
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
        if (page.actors) {
          const actors = page.actors;
          setFacet((previous) => {
            const known = new Map(previous?.scope === scope ? previous.known : undefined);
            for (const actor of actors) known.set(actor.id, actor);
            return { scope, actors, known };
          });
        }
        setFeed({ scope, key, status: "ready", items: page.items, choices: pageChoices(page), next: page.next_cursor, more: "idle" });
      },
      (error) => { if (!controller.signal.aborted) setFeed({ scope, key, status: "error", items: [], next: null, more: "idle", reference: referenceCode(error) }); },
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
  }, [enabled, businessId, scope, key, cache, filtered, filters]);
  const current = useMemo<Feed | null>(() => {
    if (!enabled || !businessId) return null;
    if (feed?.key === key) return feed;
    return kept ? { scope, key, status: "ready", items: kept.items, choices: pageChoices(kept), next: kept.next_cursor, more: "idle" } : null;
  }, [enabled, businessId, feed, kept, scope, key]);
  // Clearing a filter is also a new revision. Keep display data, not the old cursor.
  const retained = keepPreviousSearchAnswer({ scope, query: key, pending: enabled && !current },
    feed?.status === "ready" ? { scope: feed.scope, value: feed } : undefined);
  const visible = current ?? retained;
  const loadMore = useCallback(() => {
    const pending = requests.current;
    if (!current?.next || !pending || pending.key !== key || pending.loadingMore || pending.controller.signal.aborted) return;
    const cursor = current.next;
    pending.loadingMore = true;
    setFeed({ ...current, more: "loading" });
    getBusinessActivity(cursor, pending.controller.signal, filters).then(
      (page) => {
        if (!pending.controller.signal.aborted) setFeed((state) => (state?.key === key && state.next === cursor ? { ...state, items: [...state.items, ...page.items], choices: pageChoices(page), next: page.next_cursor, more: "idle" } : state));
      },
      (error) => {
        if (!pending.controller.signal.aborted) setFeed((state) => (state?.key === key ? { ...state, more: "error", moreReference: referenceCode(error) } : state));
      },
    ).finally(() => { pending.loadingMore = false; });
  }, [current, filters, key]);
  return {
    status: visible?.status ?? "loading",
    items: visible?.items ?? [],
    areas: visible?.choices?.areas ?? [],
    actionGroups: visible?.choices?.action_groups ?? [],
    actors: (facet?.scope === scope ? facet?.actors : kept?.actors) ?? [],
    knownActors: facet?.scope === scope ? facet?.known : undefined,
    next: current?.next ?? null,
    more: current?.more ?? "idle",
    reference: current?.reference,
    moreReference: current?.moreReference,
    retry: () => setAttempt((value) => value + 1),
    loadMore,
  } as const;
}
