"use client";

import { useId, useState, type CSSProperties } from "react";
import { useTranslation } from "react-i18next";
import type { ReceiptArea, ReceiptDocumentOrigin } from "@/lib/business-dossier";

export type ReceiptFraming = {
  page: number;
  onPage: (page: number) => void;
  original?: ReceiptDocumentOrigin;
  crop?: ReceiptArea | null;
  separateControls?: boolean;
  onSibling?: (draftId: string) => void;
};

function bounds(area: ReceiptArea): CSSProperties {
  return {
    left: `${area.left * 100}%`, top: `${area.top * 100}%`,
    width: `${(area.right - area.left) * 100}%`, height: `${(area.bottom - area.top) * 100}%`,
  };
}

/** Normalized coordinates stay in the same rotating paper as the pixels, not in the viewer's viewport. */
export default function ReceiptSpotlight({ origin, open, turns }: {
  origin: ReceiptDocumentOrigin; open?: (id: string) => void; turns: number;
}) {
  const { t } = useTranslation();
  const mask = useId().replaceAll(":", "");
  const [lifted, lift] = useState<string | null>(null);
  const others = origin.siblings.filter(row => row.page === origin.page && row.area);
  const sibling = others.find(row => row.draft_id === lifted);
  const highlight = sibling?.area;
  return <div className="pointer-events-none absolute inset-0 overflow-hidden">
    {origin.area ? <>
      <svg aria-hidden="true" className="absolute inset-0 h-full w-full" viewBox="0 0 1 1" preserveAspectRatio="none">
        <mask id={mask}>
          <rect width="1" height="1" fill="white" />
          {[origin.area, highlight].map((area, index) => area ? <rect key={index} x={area.left} y={area.top}
            width={area.right - area.left} height={area.bottom - area.top} fill="black" /> : null)}
        </mask>
        <rect width="1" height="1" fill="#10261e" opacity=".52" mask={`url(#${mask})`} />
      </svg>
      <span data-receipt-spotlight="" className="absolute rounded-mark ring-2 ring-inset ring-[#28915f]" style={bounds(origin.area)} />
    </> : null}
    {open ? others.map(row => {
      const name = row.name ?? t("business.dossier.row.no_data");
      return <button type="button" key={row.draft_id} aria-label={name}
        style={bounds(row.area!)} onClick={() => open(row.draft_id)}
        onPointerDown={event => event.stopPropagation()}
        onPointerEnter={() => lift(row.draft_id)} onPointerLeave={() => lift(null)}
        onFocus={() => lift(row.draft_id)} onBlur={() => lift(null)}
        className="pointer-events-auto absolute cursor-pointer rounded-mark focus-visible:outline-2 hover:shadow-lg" />;
    }) : null}
    {open && highlight ? <div aria-hidden="true" className="absolute inset-x-2 flex -translate-y-1/2 justify-center"
      style={{ top: `${(highlight.top + highlight.bottom) * 50}%` }}>
      <span className="max-w-full break-words rounded-full bg-[#172b26] px-3 py-1 text-center text-[13px] font-medium text-white shadow-md"
        style={{ transform: `rotate(${-turns * 90}deg)` }}>{sibling?.name ?? t("business.dossier.row.no_data")}</span>
    </div> : null}
  </div>;
}
