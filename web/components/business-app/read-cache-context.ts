"use client";

import { createContext, useContext, useMemo, useSyncExternalStore } from "react";
import { getChosenGrant, subscribeChosenGrant } from "@/lib/business-grant";
import { businessScope, NO_READ_CACHE, PERSON_SCOPE, readKey, type ReadCache, type ReadKeyPart } from "@/lib/read-cache";

/** The workspace's one read cache; outside a workspace, one that keeps nothing. */
export const ReadCacheContext = createContext<ReadCache>(NO_READ_CACHE);

type Parts = readonly ReadKeyPart[];
/** The cache as one screen sees it: its scope is already chosen, so a key is only the request's own parts. */
export type ScreenCache = Readonly<{
  kept: <T>(parts: Parts) => T | undefined;
  begin: <T>(parts: Parts) => (value: T) => void;
  put: <T>(parts: Parts, value: T) => void;
  forget: (parts: Parts) => void;
}>;

function screenCache(cache: ReadCache, scope: string, source: object | null): ScreenCache {
  const key = (parts: Parts) => readKey(scope, source, parts);
  return {
    kept: (parts) => cache.peek(key(parts)),
    begin: (parts) => cache.begin(key(parts)),
    put: (parts, value) => cache.put(key(parts), value),
    forget: (parts) => cache.forget(key(parts)),
  };
}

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
