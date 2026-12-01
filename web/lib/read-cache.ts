import { browserAuthGeneration } from "./browser-auth-generation";

export type ReadKeyPart = string | number | boolean | null;
export type ReadKey = Readonly<{ scope: string; id: string }>;

/** Every Business's scope at once: a write can finish after a switch, so emptying after one empties them all. */
export const BUSINESSES = "business";
export const businessScope = (grant: string | null) => `${BUSINESSES}:${grant ?? "own"}`;
export const PERSON_SCOPE = "person";

const sourceIds = new WeakMap<object, number>();
let sources = 0;
function sourceId(source: object): number {
  let id = sourceIds.get(source);
  if (id === undefined) sourceIds.set(source, (id = ++sources));
  return id;
}

/** A key is its scope (a Business's grant, or the person), the data source read through, then the request's own parts. */
export function readKey(scope: string, source: object | null, parts: readonly ReadKeyPart[]): ReadKey {
  return { scope, id: JSON.stringify([scope, source ? sourceId(source) : 0, ...parts]) };
}

export type ReadCache = Readonly<{
  peek: <T>(key: ReadKey) => T | undefined;
  /** Call as a read begins. Its answer replaces what is kept only if that was asked before it, and is dropped if the key or its scope was emptied after it began. */
  begin: <T>(key: ReadKey) => (value: T) => void;
  /** A write's answer, or what the screen shows after its own change: asked and answered now, so a read still out never replaces it. After a write that empties its scope, put it afterwards. */
  put: <T>(key: ReadKey, value: T) => void;
  /** Nothing kept for this key shows again, also from a read that is still out. */
  forget: (key: ReadKey) => void;
  /** A write in this scope, or in every scope under it: nothing kept from before it may show again. */
  invalidate: (scope: string) => void;
  clear: () => void;
}>;

/** One store per signed-in person: it keeps nothing once the browser session changes (sign-out, another account). */
export function createReadCache(): ReadCache {
  const generation = browserAuthGeneration();
  // Each answer is ordered by when it was asked, never by when it arrived.
  const entries = new Map<string, { scope: string; value: unknown; began: number }>();
  // A read that began before its scope, or its key, was last emptied is not kept.
  const emptiedAt = new Map<string, number>();
  const within = (scope: string, parent: string) => scope === parent || scope.startsWith(`${parent}:`);
  const fence = (key: ReadKey) => Math.max(emptiedAt.get(key.id) ?? 0, ...[...emptiedAt].filter(([scope]) => within(key.scope, scope)).map(([, at]) => at));
  let clock = 0;
  let cleared = 0;
  const alive = () => {
    if (browserAuthGeneration() === generation) return true;
    entries.clear();
    return false;
  };
  const land = (key: ReadKey, value: unknown, began: number) => {
    const held = entries.get(key.id);
    if (!alive() || began < cleared || began < fence(key) || (held && held.began > began)) return;
    entries.set(key.id, { scope: key.scope, value, began });
  };
  return {
    peek: <T>(key: ReadKey) => (alive() ? entries.get(key.id)?.value as T | undefined : undefined),
    begin: <T>(key: ReadKey) => {
      const began = ++clock;
      return (value: T) => land(key, value, began);
    },
    put: (key, value) => land(key, value, ++clock),
    forget: (key) => {
      emptiedAt.set(key.id, ++clock);
      entries.delete(key.id);
    },
    invalidate: (scope) => {
      emptiedAt.set(scope, ++clock);
      for (const [id, entry] of entries) if (within(entry.scope, scope)) entries.delete(id);
    },
    clear: () => {
      cleared = ++clock;
      entries.clear();
    },
  };
}

type Parts = readonly ReadKeyPart[];
/** The cache with its scope already chosen, so a key is only the request's own parts. */
export type ScreenCache = Readonly<{
  kept: <T>(parts: Parts) => T | undefined;
  begin: <T>(parts: Parts) => (value: T) => void;
  put: <T>(parts: Parts, value: T) => void;
  forget: (parts: Parts) => void;
  /** A write that does not end in the workspace's reload: nothing this scope kept before it shows again. */
  drop: () => void;
}>;

export function screenCache(cache: ReadCache, scope: string, source: object | null): ScreenCache {
  const key = (parts: Parts) => readKey(scope, source, parts);
  return {
    kept: (parts) => cache.peek(key(parts)),
    begin: (parts) => cache.begin(key(parts)),
    put: (parts, value) => cache.put(key(parts), value),
    forget: (parts) => cache.forget(key(parts)),
    drop: () => cache.invalidate(scope),
  };
}

export const NO_READ_CACHE: ReadCache = {
  peek: () => undefined,
  begin: () => () => undefined,
  put: () => undefined,
  forget: () => undefined,
  invalidate: () => undefined,
  clear: () => undefined,
};
export const NO_SCREEN_CACHE: ScreenCache = screenCache(NO_READ_CACHE, "", null);
