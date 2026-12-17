"use client";

import CutText from "@/components/ui/CutText";
import { useTranslation } from "react-i18next";
import type { ReceiptPartOrigin, ReceiptSummary } from "@/lib/business-api";
import type { BusinessDossier, RecordOrigin } from "@/lib/business-dossier";
import { sentByName } from "@/lib/sent-by";
import { resolveLanguage } from "@/lib/language-features";
import { formatTimestamp } from "../business-format";
import { useChannelLabel } from "../business-ui";
import { CHANNEL_ICON } from "../foundation/channel-icons";
import { PartChannels } from "../foundation/PartChannels";
import { DossierNoteCard, DossierSupportingCard, dossierFileSize, type DossierAnnotationsProps } from "./DossierAnnotations";
import { DossierCard, DossierRows } from "./DossierParts";
import styles from "./dossier.module.css";

function Row({ fact, label, value, icon }: { fact: string; label: string; value: string | null | undefined; icon?: React.ReactNode }) {
  const { t } = useTranslation();
  return (
    <li className={styles.row} data-fact={fact}>
      <span className={styles.label}>{label}</span>
      <span className={styles.slot}>{icon ? <span className={styles.icon}>{icon}</span> : null}</span>
      <CutText wrapOnTouch fileName={fact === "filename"} className={styles.value} data-empty={value ? undefined : true} text={value || t("business.dossier.row.no_data")} />
      <span className={styles.actions} />
    </li>
  );
}

type DetailsProps = Omit<DossierAnnotationsProps, "dossier"> & (
  | { dossier: BusinessDossier; receipt?: never }
  | { receipt: Pick<ReceiptSummary, keyof RecordOrigin>; dossier?: never }
);

export default function DossierDetails({ receipt, dossier, ...annotations }: DetailsProps) {
  const { t, i18n } = useTranslation();
  const locale = i18n.resolvedLanguage ?? resolveLanguage({});
  const channelLabel = useChannelLabel();
  const origin = dossier ? dossier.origin : receipt;
  const { busy, detailsCard, entryVisit, onSaveNote, onNoteDirty, ...supporting } = annotations;
  const parts = (dossier?.parts?.length ?? 0) > 1 ? dossier?.parts : null;
  const list = new Intl.ListFormat(locale, { type: "conjunction" });
  const shown = (field: ReceiptPartOrigin["display_fields"][number]) => parts?.filter(part => part.display_fields.includes(field)) ?? [];
  const join = (values: readonly (string | null)[]) => list.format(values.map(value => value || t("business.dossier.row.no_data")));
  const channels = shown("channel");
  const channel = origin?.channel;
  const Icon = channel ? CHANNEL_ICON[channel] : null;
  return (
    <div className={styles.stack} data-testid="dossier-details">
      <DossierCard title={t("business.dossier.details.origin")}>
        <DossierRows>
          <Row fact="channel" label={t("business.dossier.details.channel")} value={parts ? join(channels.map(part => channelLabel(part.channel))) : channel ? channelLabel(channel) : null} icon={parts && channels.length > 1 ? <PartChannels parts={parts} label={channelLabel} size={16} /> : Icon ? <Icon size={16} aria-hidden="true" /> : null} />
          <Row fact="sent_by" label={t("business.dossier.details.sent_by")} value={parts ? join(shown("sent_by").map(part => part.sent_by ? sentByName(t, part.sent_by) : null)) : origin?.sent_by ? sentByName(t, origin.sent_by) : null} />
          <Row fact="received_at" label={t("business.dossier.details.arrived")} value={origin?.received_at ? formatTimestamp(origin.received_at, locale) : null} />
        </DossierRows>
      </DossierCard>
      {dossier ? <DossierNoteCard key={`note-${dossier.draft_id}`} busy={busy} dossier={dossier} detailsCard={detailsCard} entryVisit={entryVisit} onSaveNote={onSaveNote} onNoteDirty={onNoteDirty} /> : null}
      {dossier || detailsCard === "support" ? <DossierSupportingCard key={`support-${dossier?.draft_id ?? "receipt"}`} busy={busy} dossier={dossier} detailsCard={detailsCard} entryVisit={entryVisit} {...supporting} /> : null}
      <DossierCard title={t("business.dossier.details.file")}>
        <DossierRows>
          <Row fact="filename" label={t("business.dossier.details.name")} value={parts ? join(shown("filename").map(part => part.filename)) : origin?.filename} />
          <Row fact="size" label={t("business.dossier.details.size")} value={parts ? join(shown("size_bytes").map(part => dossierFileSize(part.size_bytes, locale))) : origin?.size_bytes != null ? dossierFileSize(origin.size_bytes, locale) : null} />
        </DossierRows>
      </DossierCard>
    </div>
  );
}
