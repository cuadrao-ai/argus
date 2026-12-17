import indexedListKinds from "@cuadrao/shared/business-search-lists.json";
import { apiFetch } from "./argus-api-transport";
import type { BandejaLabel } from "./business-api";
import type { Purchase606 } from "./business-reports-api";

export const BUSINESS_SEARCH_QUERY_LIMIT = 512;
export const BUSINESS_SEARCH_KINDS = ["expenses", "ventas", "documents", "accounts", "email_deliveries", "email_senders"] as const;
export type BusinessSearchKind = (typeof BUSINESS_SEARCH_KINDS)[number];

export type BusinessSearchRow = {
  id: string;
  kind: BusinessSearchKind;
  title: string | null;
  title_is_file_name?: boolean;
  label: BandejaLabel | null;
  media_type: string | null;
  amount: string | null;
  currency: string | null;
  date: string | null;
  received_at: string | null;
  dgii_606: Purchase606 | null;
  note_snippet: { text: string; highlights: { start: number; end: number }[] } | null;
  receipt_id: string | null;
  draft_id: string | null;
  expense_id: string | null;
};

export type BusinessSearchGroup = { kind: BusinessSearchKind; total: number; rows: BusinessSearchRow[] };
export type BusinessSearchResult = { groups: BusinessSearchGroup[] };

export function searchBusiness(q: string, signal?: AbortSignal, scope?: "bandeja"): Promise<BusinessSearchResult> {
  const params = new URLSearchParams({ q });
  if (scope) params.set("scope", scope);
  return apiFetch(`/business/search?${params}`, { businessRead: "collection", signal });
}

export type IndexedList = keyof typeof indexedListKinds;
// JSON imports widen arrays to string[]; the shared catalog contains index kinds.
export const INDEXED_LIST_KINDS = indexedListKinds as Readonly<Record<IndexedList, readonly BusinessSearchKind[]>>;

export function searchListMatches(list: IndexedList, q: string, signal?: AbortSignal): Promise<Partial<Record<BusinessSearchKind, string[]>>> {
  return apiFetch(`/business/search/matches?${new URLSearchParams({ q, list })}`, { businessRead: "collection", signal });
}

export type BusinessSearchRecent = { id: string; q: string; searched_at: string };

/** What this person searched lately, newest first. */
export async function listBusinessSearchRecents(): Promise<BusinessSearchRecent[]> {
  const body = await apiFetch<{ items?: unknown }>("/business/search/recents", { businessRead: "resource" });
  return (Array.isArray(body?.items) ? body.items as BusinessSearchRecent[] : []).filter((item) => typeof item?.id === "string" && typeof item.q === "string");
}

/** These writes answer 201 or 204 with no body, which the shared fetch then fails to read as JSON. */
async function writeWithoutBody(path: string, init: RequestInit): Promise<void> {
  try {
    await apiFetch(path, init);
  } catch (error) {
    if (!(error instanceof SyntaxError)) throw error;
  }
}

export async function addBusinessSearchRecent(q: string): Promise<void> {
  await writeWithoutBody("/business/search/recents", { method: "POST", body: JSON.stringify({ q }) });
}

export async function removeBusinessSearchRecent(id: string): Promise<void> {
  await writeWithoutBody(`/business/search/recents/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export async function clearBusinessSearchRecents(): Promise<void> {
  await writeWithoutBody("/business/search/recents", { method: "DELETE" });
}
