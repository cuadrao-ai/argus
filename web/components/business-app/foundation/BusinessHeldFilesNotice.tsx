"use client";

import { ChevronRight, Inbox } from "lucide-react";
import { useTranslation } from "react-i18next";

import type { HeldFilesNotice } from "@/lib/business-notifications";
import styles from "./business-notifications.module.css";

type Props = {
  notice: HeldFilesNotice;
  /** Unread when the panel opened; the dot stays while it is open. */
  fresh: boolean;
  onOpen?: () => void;
};

/** The person's WhatsApp files waiting for a Business. The server counts them; the whole row opens them in Ajustes. */
export default function BusinessHeldFilesNotice({ notice, fresh, onOpen }: Props) {
  const { t } = useTranslation();
  return <li data-notice={notice.id} className={styles.heldFiles}>
    <button type="button" className={styles.heldFilesOpen} disabled={!onOpen} onClick={onOpen}>
      <span aria-hidden="true" className={`rounded-item ${styles.tile} ${styles.tileUnnamed}`}><Inbox size={18} /></span>
      <span className="min-w-0">
        <span className={styles.rowHeading}>
          <span className={styles.unreadTitle}>{t("business.notifications.whatsapp_files.title")}</span>
          {fresh ? <span role="img" aria-label={t("business.notifications.unread_label")} className={`${styles.dot} self-center`} /> : null}
        </span>
        <span className={styles.heldFilesBody}>
          <span className={styles.invitationMeta}>{t("business.notifications.whatsapp_files.body", { count: notice.count })}</span>
          <ChevronRight aria-hidden="true" size={18} className={styles.heldFilesChevron} />
        </span>
      </span>
    </button>
  </li>;
}
