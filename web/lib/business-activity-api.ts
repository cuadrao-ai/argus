import { apiFetch } from "./argus-api-transport";
import type { AvatarTheme } from "./avatar-theme";
import type { PersonName } from "./person-name";

/**
 * GET /business/activity (#1407): who changed what in the working Business, newest first. The working Business is
 * the chosen grant's (apiFetch sends X-Business-Grant), else the caller's own. Read-only; 25 rows a page.
 */
/** A person named as `PersonName` says; automated work names no one, and the screen words it. */
export type BusinessActivityActor =
  | (PersonName & { kind: "member" | "owner_via_agent"; photo_url?: string | null; photo_version?: string | null; avatar_theme?: AvatarTheme | null })
  | { kind: "extractor"; display_name: null; email?: null; shown_as: null };
export type BusinessActivityArea = "documents" | "records" | "invoicing" | "business";
export type BusinessActivityActionGroup = "uploads" | "reading" | "reviews" | "approvals" | "edits" | "files" | "invoices" | "access" | "settings";
export type BusinessActivityItem = {
  id: string;
  occurred_at: string;
  /** null when the source recorded no actor. */
  actor: BusinessActivityActor | null;
  action: string;
  count?: number | null;
  area?: BusinessActivityArea | null;
  group?: BusinessActivityActionGroup | null;
  restricted?: boolean;
  /** How an uploaded receipt came in when not through the web. The server says it; nothing here infers it. */
  channel?: "whatsapp" | null;
  /** `purged`: the document is gone for good, so it has no label and nothing opens it. */
  object: { kind: "draft" | "receipt" | "grant" | "invite"; id: string; label?: string; purged?: boolean } | null;
};
export type BusinessActivityPage = {
  items: BusinessActivityItem[];
  next_cursor: string | null;
  actors?: (BusinessActivityActor & { id: string })[] | null;
  areas?: BusinessActivityArea[];
  action_groups?: BusinessActivityActionGroup[];
};
export type BusinessActivityQuery = {
  q?: string;
  from?: string;
  to?: string;
  actor?: readonly string[];
  area?: readonly string[];
  action_group?: readonly string[];
};

export function getBusinessActivity(cursor: string | null, signal?: AbortSignal, filters: BusinessActivityQuery = {}): Promise<BusinessActivityPage> {
  const query = new URLSearchParams({ limit: "25" });
  if (cursor) query.set("cursor", cursor);
  for (const field of ["q", "from", "to"] as const) {
    const value = filters[field];
    if (value) query.set(field, value);
  }
  for (const field of ["actor", "area", "action_group"] as const) {
    for (const value of filters[field] ?? []) query.append(field, value);
  }
  return apiFetch(`/business/activity?${query}`, { signal, businessRead: "collection" });
}

/**
 * The rows whose person or named object holds `q`, matched by the server. One answer scans a bounded stretch of the
 * history, so it can come back empty with a cursor: this follows it to the first rows, or to the end.
 */
export async function searchBusinessActivity(q: string, cursor: string | null = null, signal?: AbortSignal): Promise<BusinessActivityPage> {
  let page = await getBusinessActivity(cursor, signal, { q });
  while (page.items.length === 0 && page.next_cursor) page = await getBusinessActivity(page.next_cursor, signal, { q });
  return page;
}
