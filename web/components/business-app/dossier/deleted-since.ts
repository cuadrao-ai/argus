import type { TFunction } from "i18next";
import type { BusinessDossier } from "@/lib/business-dossier";
import { recordGone } from "@/lib/failure-screen";
import type { BusinessDataSource } from "../business-data";
import { showToast } from "../foundation/toasts";

export function showRecordGone(t: TFunction): void {
  showToast({ kind: "info", text: t("business.review.gone") });
}

type DossierRead = Pick<BusinessDataSource, "dossier">;

export function readAfterConflict(source: DossierRead, draftId: string): Promise<BusinessDossier | "deleted" | null> {
  return source.dossier(draftId).then((fresh) => (fresh.deleted ? "deleted" : fresh), (error: unknown) => (recordGone(error) ? "deleted" : null));
}

export async function deletedSince(source: DossierRead, draftId: string, error: unknown): Promise<boolean> {
  if (recordGone(error)) return true;
  return (error as { code?: string } | null)?.code === "stale_version" && (await readAfterConflict(source, draftId)) === "deleted";
}
