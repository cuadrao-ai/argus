"use client";

import { useCallback, useEffect, useRef } from "react";
import { HandHeart } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { RecordsExportFile } from "@/lib/business-reports-api";
import { recordInvitationCard } from "@/lib/personal-invitations";
import { useBusiness } from "../BusinessWorkspace";
import { withdrawToastQuestions, type ToastQuestion } from "../foundation/toasts";

export type ExportInviteCard = (file: RecordsExportFile) => ToastQuestion | undefined;

/**
 * The question an export's result notice may turn into. The server's answer to the
 * export says whether to ask and names the form; this words it and reports back.
 */
export function useExportInviteCard(): ExportInviteCard {
  const { t } = useTranslation();
  const { bridge, panel, userId } = useBusiness();
  const open = bridge?.openPersonalInvitation;
  const here = useRef(false);
  // Leaving this screen is the person moving on, whether the file has arrived or not.
  useEffect(() => {
    here.current = true;
    return () => { here.current = false; withdrawToastQuestions(); };
  }, [panel]);
  return useCallback((file) => !here.current || !file.inviteCard || !open || !userId ? undefined : {
    icon: HandHeart,
    text: t("cuadrao_invitation.after_export", { form: file.inviteCard }),
    action: { label: t("cuadrao_invitation.title"), run: open },
    onShown: () => recordInvitationCard("shown", userId),
    onClosed: () => recordInvitationCard("closed", userId),
  }, [open, t, userId]);
}
