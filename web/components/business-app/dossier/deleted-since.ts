import type { BusinessDossier } from "@/lib/business-dossier";
import { recordGone } from "@/lib/failure-screen";
import type { BusinessDataSource } from "../business-data";
import type { GoneAnswer } from "../foundation/toast-outcomes";

type DossierRead = Pick<BusinessDataSource, "dossier">;

export function readAfterConflict(source: DossierRead, draftId: string): Promise<BusinessDossier | GoneAnswer | null> {
  return source.dossier(draftId).then(
    (document) => document.draft_id !== draftId ? null : document.deleted ? { document: { draft_id: document.draft_id, deleted: true }, draftId } : document,
    (error: unknown) => recordGone(error) ? { error } : null,
  );
}

export async function deletedSince(source: DossierRead, draftId: string, error: unknown): Promise<GoneAnswer | null> {
  if (recordGone(error)) return { error };
  if ((error as { code?: string } | null)?.code !== "stale_version") return null;
  const answer = await readAfterConflict(source, draftId);
  return answer && !("draft_id" in answer) ? answer : null;
}
