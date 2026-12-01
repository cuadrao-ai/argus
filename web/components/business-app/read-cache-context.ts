"use client";

import { createContext, useContext, useMemo, useSyncExternalStore } from "react";
import { getChosenGrant, subscribeChosenGrant } from "@/lib/business-grant";
import { businessScope, NO_READ_CACHE, PERSON_SCOPE, screenCache, type ReadCache, type ScreenCache } from "@/lib/read-cache";

/** The workspace's one read cache; outside a workspace, one that keeps nothing. */
export const ReadCacheContext = createContext<ReadCache>(NO_READ_CACHE);
export const useReadCache = () => useContext(ReadCacheContext);

/** What a screen of the chosen Business keeps, read through `source`. Another Business's keys are never reached. */
export function useBusinessCache(source: object): ScreenCache {
  const cache = useContext(ReadCacheContext);
  const grant = useSyncExternalStore(subscribeChosenGrant, getChosenGrant, () => null);
  return useMemo(() => screenCache(cache, businessScope(grant), source), [cache, grant, source]);
}

/** What follows the person whichever Business is chosen: WhatsApp's link and its held files. */
export function usePersonCache(): ScreenCache {
  const cache = useContext(ReadCacheContext);
  return useMemo(() => screenCache(cache, PERSON_SCOPE, null), [cache]);
}
