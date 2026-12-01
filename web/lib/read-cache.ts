import { browserAuthGeneration } from "./browser-auth-generation";

/**
 * What the Business screens last showed, so a screen shown again draws it at once while its own read asks the server
 * quietly. One store belongs to one signed-in person in one browser session: the workspace makes it, and it keeps
 * nothing once the session changes (sign-out, another account).
 *
 * Every key starts with its scope: the chosen Business's grant, or the person for what follows no Business. The rest
 * of the key is the request's own parts (period, filters, page, language where the answer depends on it).
 */
export type ReadKeyPart = string | number | boolean | null;
export type ReadKey = Readonly<{ scope: string; id: string }>;

/** Every Business's scope at once: a write can finish after a switch, so a reload empties them all. */
export const BUSINESSES = "business";
export const businessScope = (grant: string | null) => `${BUSINESSES}:${grant ?? "own"}`;
export const PERSON_SCOPE = "person";

// Sample and live data never share a key: each data source a screen reads through gets its own number.
const sourceIds = new WeakMap<object, number>();
let sources = 0;
function sourceId(source: object): number {
  let id = sourceIds.get(source);
  if (id === undefined) sourceIds.set(source, (id = ++sources));
  return id;
}

export function readKey(scope: string, source: object | null, parts: readonly ReadKeyPart[]): ReadKey {
  return { scope, id: JSON.stringify([scope, source ? sourceId(source) : 0, ...parts]) };
}

export type ReadCache = Readonly<{
  peek: <T>(key: ReadKey) => T | undefined;
  /** Call as a read begins. Its answer is kept unless the key was written, or its scope emptied, after it began. */
  begin: <T>(key: ReadKey) => (value: T) => void;
  /** A write's answer, or what the screen shows after its own change. */
  put: <T>(key: ReadKey, value: T) => void;
  /** Nothing kept for this key shows again, also from a read that is still out. */
  forget: (key: ReadKey) => void;
  /** A write in this scope, or in every scope under it: nothing kept from before it may show again. */
  invalidate: (scope: string) => void;
  clear: () => void;
}>;

export function createReadCache(): ReadCache {
  const generation = browserAuthGeneration();
  const entries = new Map<string, { scope: string; value: unknown; at: number }>();
  // When a scope, or one key, was last emptied: a read that began before then is not kept.
  const emptied = new Map<string, number>();
  const within = (scope: string, parent: string) => scope === parent || scope.startsWith(`${parent}:`);
  const fence = (key: ReadKey) => Math.max(emptied.get(key.id) ?? 0, ...[...emptied].filter(([scope]) => within(key.scope, scope)).map(([, at]) => at));
  let clock = 0;
  let cleared = 0;
  const alive = () => {
    if (browserAuthGeneration() === generation) return true;
    entries.clear();
    return false;
  };
  const land = (key: ReadKey, value: unknown, began: number) => {
    const held = entries.get(key.id);
    if (!alive() || began < cleared || began < fence(key) || (held && held.at > began)) return;
    entries.set(key.id, { scope: key.scope, value, at: ++clock });
  };
  return {
    peek: <T>(key: ReadKey) => (alive() ? entries.get(key.id)?.value as T | undefined : undefined),
    begin: <T>(key: ReadKey) => {
      const began = ++clock;
      return (value: T) => land(key, value, began);
    },
    put: (key, value) => land(key, value, ++clock),
    forget: (key) => {
      emptied.set(key.id, ++clock);
      entries.delete(key.id);
    },
    invalidate: (scope) => {
      emptied.set(scope, ++clock);
      for (const [id, entry] of entries) if (within(entry.scope, scope)) entries.delete(id);
    },
    clear: () => {
      cleared = ++clock;
      entries.clear();
    },
  };
}

type Parts = readonly ReadKeyPart[];
/** The cache as one screen sees it: its scope is already chosen, so a key is only the request's own parts. */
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

/** Outside a workspace nothing is kept: each screen reads as it mounts. */
export const NO_READ_CACHE: ReadCache = {
  peek: () => undefined,
  begin: () => () => undefined,
  put: () => undefined,
  forget: () => undefined,
  invalidate: () => undefined,
  clear: () => undefined,
};
