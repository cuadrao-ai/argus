import { unauthenticatedApiFetch } from "./argus-api-transport";

/** Availability never depends on a visitor's code, address or account. */
export async function personalInvitationsAvailable(): Promise<boolean> {
  try {
    const answer = await unauthenticatedApiFetch<{ enabled?: boolean }>("/personal-invitations/available", { cache: "no-store", credentials: "omit" });
    return answer.enabled === true;
  } catch (error) {
    if ((error as { status?: number } | null)?.status === 404) return false;
    throw error;
  }
}
