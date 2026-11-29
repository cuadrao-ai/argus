import { z } from "zod";
import { CUADRAO_API_BASE_URL } from "./argus-api-transport";
import { takeInviteLandingProof } from "./business-pending-invite";

const pending = z.object({
  state: z.literal("pending"),
  business_name: z.string().min(1),
  inviter_name: z.string().min(1),
  role: z.enum(["owner", "admin", "editor", "viewer"]),
  expires_at: z.iso.datetime({ offset: true }),
});
type Pending = z.infer<typeof pending>;
export type InviteLanding = Pending | { state: "unavailable" } | null;

export async function loadInviteLanding(): Promise<InviteLanding> {
  const proof = takeInviteLandingProof();
  if (proof === false) return null;
  if (!proof) return { state: "unavailable" };
  try {
    const response = await fetch(`${CUADRAO_API_BASE_URL}/business/invitations/landing`, {
      method: "POST",
      body: JSON.stringify(proof),
      headers: { "Content-Type": "application/json" },
      credentials: "omit",
      cache: "no-store",
      referrerPolicy: "no-referrer",
      signal: AbortSignal.timeout(5_000),
    });
    if (response.ok) {
      const result = pending.safeParse(await response.json());
      if (result.success) return result.data;
    }
  } catch {
    // The ordinary form still works when the preview can't be read.
  }
  return { state: "unavailable" };
}
