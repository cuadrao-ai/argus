/**
 * The bell's list: the notices the server holds for the signed-in person,
 * from any Business. The server owns the list and what was read; the web
 * renders them and never builds either.
 */

import { z } from "zod";

import { apiFetch } from "./argus-api-transport";

const invitation = z.object({
  id: z.string(),
  kind: z.literal("invitation_received"),
  business_id: z.string(),
  business_name: z.string().nullable(),
  requested_role: z.enum(["owner", "admin", "editor", "viewer"]),
  unread: z.boolean(),
});
const heldFiles = z.object({
  id: z.string(),
  kind: z.literal("whatsapp_files_waiting"),
  count: z.number().int().positive(),
  unread: z.boolean(),
});
const notice = z.discriminatedUnion("kind", [invitation, heldFiles]);
const kinds: ReadonlySet<string> = new Set(notice.options.map((option) => option.shape.kind.value));
const notices = z.object({ items: z.array(z.looseObject({ kind: z.string() })) });

/** An invitation addressed to the person; `id` is the invitation's id. */
export type InvitationNotice = z.infer<typeof invitation>;
/** The person's WhatsApp files waiting in Archivos sin negocio; `id` names the newest waiting file. */
export type HeldFilesNotice = z.infer<typeof heldFiles>;
export type BusinessNotice = InvitationNotice | HeldFilesNotice;

/** A kind this build does not know is left out. A known kind with another shape still fails the read. */
export async function getBusinessNotices(signal?: AbortSignal): Promise<BusinessNotice[]> {
  const { items } = notices.parse(await apiFetch<unknown>("/business/notifications", { signal }));
  return items.filter((item) => kinds.has(item.kind)).map((item) => notice.parse(item));
}

export async function markBusinessNoticesRead(ids: readonly string[]): Promise<void> {
  await apiFetch<unknown>("/business/notifications/read", { method: "POST", body: JSON.stringify({ ids }) });
}
