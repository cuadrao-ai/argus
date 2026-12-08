const SEARCH_DELAY_MS = 150;

/** Cancel the wait and discard an old answer, even when the read ignores its signal. */
export function searchAfterPause<T>(signal: AbortSignal, read: (signal: AbortSignal) => Promise<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) { reject(signal.reason); return; }
    const abort = () => { clearTimeout(timer); reject(signal.reason); };
    const timer = setTimeout(async () => {
      try { resolve(await read(signal)); }
      catch (error) { reject(error); }
      finally { signal.removeEventListener("abort", abort); }
    }, SEARCH_DELAY_MS);
    signal.addEventListener("abort", abort, { once: true });
  });
}

type SearchWait = { scope: string | undefined; query: string; pending: boolean };
type ScopedAnswer<T> = { scope: string | undefined; value: T };

/** A waiting search can keep its last successful answer, including an unfiltered list. */
export function keepPreviousSearchAnswer<T>(search: SearchWait, previous: ScopedAnswer<T> | undefined): T | undefined {
  if (!search.pending || !search.query || !previous || previous.scope !== search.scope) return undefined;
  return previous.value;
}
