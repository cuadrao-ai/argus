"use client";

import { useLayoutEffect, useSyncExternalStore } from "react";
import { INDEXED_LIST_KINDS } from "@/lib/business-search-api";
import { getChosenGrant } from "@/lib/business-grant";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import type { RecordKind } from "../transacciones/transacciones-model";

/**
 * A list keeps owning its text query: Registros' lives in its report request and URL, Bandeja's in its return
 * position, each Facturación section's in that section. While the list is on screen it lends the query and its setter
 * here, and the top bar's search button and the search window read and write through the loan. No loan, no scope.
 */
export type SearchResultList = "inbox" | "transactions";
export type RecordSearchKind = RecordKind;
export type SearchableList = "inbox" | "transactions" | "invoices" | "customers" | "schedules" | "activity";

/**
 * Each list's screen (the panel it sits on), the locale key that names it in "En <lista>", and the search results
 * and actions its scoped window keeps. Facturación's sections are three lists on one screen, one on show at a time;
 * the Business search finds none of their records, so their scope offers only "Filtrar <lista> por …". Actividad
 * has no query of its own (`ownQuery: false`): its screen alone scopes the search, to the rows the server finds.
 */
export const SEARCHABLE_LISTS: Readonly<Record<SearchableList, { screen: string; place: string; groups: readonly string[]; actions: readonly string[]; ownQuery?: false }>> = {
  inbox: { screen: "inbox", place: "business.nav.inbox", groups: [...INDEXED_LIST_KINDS.bandeja, "email_senders"], actions: ["add", "copy_forward"] },
  transactions: { screen: "transactions", place: "business.nav.transactions", groups: INDEXED_LIST_KINDS.registros, actions: ["add", "export"] },
  invoices: { screen: "invoicing", place: "business.invoicing_preview.invoices_tab", groups: [], actions: [] },
  customers: { screen: "invoicing", place: "business.invoicing_preview.customers_tab", groups: [], actions: [] },
  schedules: { screen: "invoicing", place: "business.invoicing_preview.schedules_tab", groups: [], actions: [] },
  activity: { screen: "activity", place: "business.nav.activity", groups: ["activity"], actions: [], ownQuery: false },
};

/** Search is always available in the Business shell. */
export const barSearchAvailable = true;

/** Whether a list's search lives in the top bar now: a wide screen with bar search. A phone keeps the list's field. */
export function useSearchInBar(): boolean {
  return !useResponsiveLayout().isBelowTablet && barSearchAvailable;
}

type Loan = { query: string; setQuery: (query: string, kind?: RecordSearchKind) => void; maxLength?: number; inBar?: boolean };

const loans = new Map<SearchableList, Loan>();
let pending: { list: SearchResultList; query: string; kind?: RecordSearchKind; grant: string | null } | null = null;

export function requestListSearch(list: SearchResultList, query: string, kind?: RecordSearchKind) {
  if (loans.has(list)) applyListSearch(list, query, kind);
  else pending = { list, query, kind, grant: getChosenGrant() };
}

export function clearPendingListSearch() { pending = null; }

const listeners = new Set<() => void>();
const emit = () => { for (const listener of listeners) listener(); };
function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

/** Writes `query` through the list's current setter: the search window's "filter this list" row. */
export function applyListSearch(list: SearchableList, query: string, kind?: RecordSearchKind) {
  const loan = loans.get(list);
  loan?.setQuery(loan.maxLength ? query.slice(0, loan.maxLength) : query, kind);
}

/** Called by the list on every render; `loan` is null while the list keeps its own search field. */
export function useLendListSearch(list: SearchableList, loan: Loan | null) {
  const query = loan?.query;
  const setQuery = loan?.setQuery;
  const maxLength = loan?.maxLength;
  const inBar = loan?.inBar ?? true;
  useLayoutEffect(() => {
    if (query === undefined || setQuery === undefined) {
      if (loans.delete(list)) emit();
      return;
    }
    // A list hands a fresh setter every render; only a new query, cap or loan is news to the readers.
    const current = loans.get(list);
    if (current && current.query === query && current.maxLength === maxLength && current.inBar === inBar) { current.setQuery = setQuery; return; }
    loans.set(list, { query, setQuery, maxLength, inBar });
    if (pending?.list === list) {
      const { query: requested, kind, grant } = pending;
      pending = null;
      if (grant === getChosenGrant()) applyListSearch(list, requested, kind);
    }
    emit();
  }, [list, query, setQuery, maxLength, inBar]);
  useLayoutEffect(() => () => { if (loans.delete(list)) emit(); }, [list]);
}

const LISTS = Object.keys(SEARCHABLE_LISTS) as SearchableList[];

function scopedOn(screen: string | undefined): SearchableList | null {
  for (const [list, loan] of loans) if (loan.inBar && SEARCHABLE_LISTS[list].screen === screen) return list;
  return LISTS.find((list) => SEARCHABLE_LISTS[list].ownQuery === false && SEARCHABLE_LISTS[list].screen === screen) ?? null;
}

/**
 * The list the search on `screen` starts scoped to: the one that lends its query now, or the screen's list with no
 * query of its own. Re-renders only when that changes, not on every keystroke.
 */
export function useScopedList(screen: string | undefined): SearchableList | null {
  return useSyncExternalStore(subscribe, () => scopedOn(screen), () => null);
}

/** The bar's side: the lent query of `list`, or null when that list is not lending one. */
export function useListSearchLoan(list: SearchableList | null): Loan | null {
  return useSyncExternalStore(subscribe, () => (list ? loans.get(list) ?? null : null), () => null);
}
