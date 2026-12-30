"use client";

import { useEffect, useRef, useState } from "react";
import { matchesCustomer, type BusinessCustomer } from "./business-customer";
import { useListSearch } from "./use-list-search";

export type CustomerSearch = (text: string, signal: AbortSignal) => Promise<BusinessCustomer[]>;
/** Who looks for another customer types, so the list stays short. */
const SHOWN = 5;

/** The saved customers that fit a text. The server says who fits; until it answers, the rows on screen that fit stay. The full invoicing shell has no server and looks in its own `customers`. */
export function useCustomerSearch(text: string, customers: BusinessCustomer[], search?: CustomerSearch) {
  const ask = useListSearch(), live = useRef(search);
  useEffect(() => { live.current = search; });
  const [found, setFound] = useState<{ text: string; rows: BusinessCustomer[] } | null>(null);
  const [attempt, setAttempt] = useState(0), [failed, setFailed] = useState<string | null>(null);
  const question = `${attempt}:${text}`;
  useEffect(() => {
    if (!live.current) return;
    const abort = new AbortController();
    void ask("customers", text, abort.signal, signal => live.current!(text, signal))
      .then(rows => { if (!abort.signal.aborted) setFound({ text, rows }); }, () => { if (!abort.signal.aborted) setFailed(`${attempt}:${text}`); });
    return () => abort.abort();
  }, [text, attempt, ask]);
  const fitting = (rows: BusinessCustomer[]) => rows.filter(customer => customer.status === "active" && matchesCustomer(customer, text));
  if (!search) return { rows: fitting(customers).slice(0, SHOWN), status: "ready" as const, retry: () => undefined };
  const answered = found?.text === text;
  return { rows: (answered ? found.rows : fitting(found?.rows ?? [])).slice(0, SHOWN), status: answered ? "ready" as const : failed === question ? "failed" as const : "pending" as const, retry: () => setAttempt(value => value + 1) };
}
