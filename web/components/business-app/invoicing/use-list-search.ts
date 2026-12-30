import { useCallback, useRef } from "react";
import { keepPreviousSearchAnswer, searchAfterPause } from "@/lib/search-request";

type Question = { search: string; page: number };
const besidesText = (question: Question) => JSON.stringify({ ...question, search: "", page: 1 });

/** Only typing waits: a new text pauses before it asks, and anything else asks at once. */
export function useListSearch() {
  const last = useRef(new Map<string, string>());
  return useCallback(<T>(list: string, search: string, signal: AbortSignal, read: (signal: AbortSignal) => Promise<T>) => {
    const before = last.current.get(list);
    last.current.set(list, search);
    return search && before !== undefined && search !== before ? searchAfterPause(signal, read) : read(signal);
  }, []);
}

/** The question whose rows stay on screen while a new text gets its answer. */
export const rowsWhileSearching = <Q extends Question>(asked: Q, answered: Q | undefined): Q | undefined =>
  keepPreviousSearchAnswer({ scope: besidesText(asked), query: asked.search, pending: asked !== answered }, answered && { scope: besidesText(answered), value: answered });
