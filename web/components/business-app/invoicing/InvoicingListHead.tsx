"use client";

import { useEffect, useRef, type ComponentProps, type ReactNode } from "react";
import { Search } from "lucide-react";
import { hasOpenOverlay } from "@/components/layout/overlayStack";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import BusinessListTabs from "../foundation/BusinessListTabs";
import { useLendListSearch, useSearchInBar } from "../foundation/list-search";
import styles from "./lists.module.css";
import workspace from "./invoicing-preview.module.css";

type Props<T extends string> = {
  list: "invoices" | "customers";
  searchLabel: string;
  query: string;
  onQuery: (query: string) => void;
  tabs: ComponentProps<typeof BusinessListTabs<T>>;
  filters?: ReactNode;
  create?: ReactNode;
  /** The round button with the list's settings; nothing while the list holds nothing to arrange. */
  options?: ReactNode;
};
/** The search, the tabs and the buttons of one list. A phone keeps the search beside the settings; from the tablet stop up the top bar holds it. */
export default function InvoicingListHead<T extends string>({ list, searchLabel, query, onQuery, tabs, filters, create, options }: Props<T>) {
  const input = useRef<HTMLInputElement>(null);
  const { isBelowTablet: phone } = useResponsiveLayout();
  const searchInBar = useSearchInBar();
  useLendListSearch(list, searchInBar ? { query, setQuery: onQuery, maxLength: 200 } : null);
  // With the search in the top bar, ⌘K is the bar's.
  useEffect(() => {
    if (searchInBar) return;
    const focus = (event: KeyboardEvent) => { if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k" && !hasOpenOverlay()) { event.preventDefault(); event.stopImmediatePropagation(); input.current?.focus(); } };
    window.addEventListener("keydown", focus, true);
    return () => window.removeEventListener("keydown", focus, true);
  }, [searchInBar]);
  const field = searchInBar ? null : <label className={workspace.search}><Search size={18} aria-hidden="true" /><input ref={input} type="search" maxLength={200} aria-label={searchLabel} placeholder={searchLabel} value={query} onChange={event => onQuery(event.target.value)} /></label>;
  const strip = <div className={styles.tabs}><BusinessListTabs {...tabs} /></div>;
  if (phone) return <>
    <div className={styles.find}>{field}{options}</div>
    {strip}
    {filters ? <div className={styles.tools}>{filters}</div> : null}
  </>;
  return <>
    {strip}
    {field || filters || create || options ? <div className={styles.tools}>{field}{filters}{create || options ? <span className={styles.end}>{create}{options}</span> : null}</div> : null}
  </>;
}
