"use client";

import { useTranslation } from "react-i18next";
import { Tooltip } from "@/components/ui/Tooltip";
import type { ReceiptPartOrigin } from "@/lib/business-api";
import { CHANNEL_ICON } from "./channel-icons";
import { FOCUS_RING } from "./presentation";

export function PartChannels({ parts, label, size = 15 }: {
  parts: readonly ReceiptPartOrigin[];
  label: (channel: ReceiptPartOrigin["channel"]) => string;
  size?: number;
}) {
  const { t } = useTranslation();
  const channels = parts.filter(part => part.display_fields.includes("channel"));
  const lines = parts.map(({ channel }, index) => t("business.dossier.parts.label", { n: index + 1, channel: label(channel) }));
  return <Tooltip content={lines.join("\n")} side="top">
    <span role="group" tabIndex={0} aria-label={lines.join(", ")} className={`inline-flex min-w-0 items-center gap-1.5 rounded-mark ${FOCUS_RING}`}>
      {channels.map(({ channel }) => { const Icon = CHANNEL_ICON[channel]; return <Icon key={channel} size={size} aria-hidden="true" />; })}
    </span>
  </Tooltip>;
}
