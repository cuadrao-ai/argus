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

/** An older answer stays visible only for the same viewer, Business and search list. */
export function sameSearchScope(scope: string | undefined, answeredScope: string | undefined): boolean {
  return answeredScope === scope;
}
