"use client";

import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { ReferenceCode } from "@/components/status/ReferenceCode";
import { useBusiness } from "../BusinessWorkspace";
import { secondaryButtonClass } from "../business-ui";
import { SURFACE_CARD } from "../foundation/surfaces";
import { receiptTarget } from "./held-rows";
import { useAcceptFailures } from "./background-accepts";

/**
 * An approval Aceptar y siguiente sent that the server did not record, said on whichever record is open now: the
 * record's name, the existing line, and the way back to it. The line goes once that record's own dossier opens.
 * Null when there is none, so the frame draws no notice.
 */
export function useAcceptFailureNotice(openDraftId: string | null): ReactNode {
  const { t } = useTranslation();
  const { openPanel, panel } = useBusiness();
  const failures = useAcceptFailures().filter((accept) => accept.draftId !== openDraftId);
  if (!failures.length) return null;
  const origin = panel?.kind === "receipt" || panel?.kind === "draft" ? panel : null;
  return failures.map((accept) => (
    <div key={accept.draftId} role="alert" data-testid="accept-failed" className={SURFACE_CARD}>
      <p className="text-[15px] font-medium leading-[22px] text-[#172b26] dark:text-white">{accept.title}</p>
      <p className="mt-1 text-[14px] leading-5 text-[#9e2f39] dark:text-[#ec9aa0]">{t(accept.failure!.text)}</p>
      {accept.failure?.reference ? <div className="text-[#9e2f39] dark:text-[#ec9aa0]"><ReferenceCode reference={accept.failure.reference} /></div> : null}
      <button
        type="button"
        className={`${secondaryButtonClass} mt-3`}
        onClick={() => openPanel({ ...receiptTarget(accept.draftId, { receipt_id: accept.receiptId, draft_id: accept.draftId }), ...(origin?.reviewList ? { list: origin.list, reviewList: origin.reviewList } : {}) })}
      >{t("business.search.open_record")}</button>
    </div>
  ));
}
