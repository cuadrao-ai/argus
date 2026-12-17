"use client";

import { useId, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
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

type Size = { width: number; height: number };

function SiblingLabel({ area, name, turns, size }: { area: ReceiptArea; name: string; turns: number; size: Size }) {
  const label = useRef<HTMLSpanElement>(null);
  const [measured, setMeasured] = useState<Size>({ width: 0, height: 0 });
  const x = (area.left + area.right) / 2;
  const y = (area.top + area.bottom) / 2;
  const quarter = (turns % 4 + 4) % 4;
  const rotated = quarter % 2 === 1;
  const width = rotated ? size.height : size.width;
  const height = rotated ? size.width : size.height;
  const [cx, cy] = [[x, y], [1 - y, x], [1 - x, 1 - y], [y, 1 - x]][quarter];
  const center = { x: cx * width, y: cy * height };
  const inset = 8;
  // Prefer wrapping around the receipt's center. Very close to an edge, leave a readable width and shift in.
  const maxWidth = Math.max(1, Math.min(width - 2 * inset, Math.max(112, Math.min(center.x, width - center.x) * 2 - 2 * inset)));

  useLayoutEffect(() => {
    const node = label.current;
    if (!node) return;
    const measure = () => {
      const width = node.offsetWidth, height = node.offsetHeight;
      setMeasured(previous => previous.width === width && previous.height === height ? previous : { width, height });
    };
    measure();
    const resize = new ResizeObserver(measure);
    resize.observe(node);
    return () => resize.disconnect();
  }, [name, maxWidth]);

  const inside = (ideal: number, side: number, extent: number) => {
    const edge = Math.min(side / 2, extent / 2 + inset);
    return Math.max(edge, Math.min(side - edge, ideal));
  };
  // Counter-rotate the label plane, keeping its box upright in the rotated paper's exact bounds.
  return <div aria-hidden="true" className="absolute left-1/2 top-1/2"
    style={{ width, height, transform: `translate(-50%, -50%) rotate(${-turns * 90}deg)` }}>
    <span ref={label} data-receipt-sibling-label="" className="absolute w-max -translate-x-1/2 -translate-y-1/2 rounded-full bg-[#172b26] px-3 py-1 text-center text-[13px] font-medium text-white shadow-md [overflow-wrap:anywhere]"
      style={{ left: inside(center.x, width, measured.width), top: inside(center.y, height, measured.height), maxWidth }}>{name}</span>
  </div>;
}

/** Normalized coordinates stay in the same rotating paper as the pixels, not in the viewer's viewport. */
export default function ReceiptSpotlight({ origin, open, turns, size }: {
  origin: ReceiptDocumentOrigin; open?: (id: string) => void; turns: number; size: Size;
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
    {open && sibling && highlight ? <SiblingLabel key={sibling.draft_id}
      area={highlight} name={sibling.name ?? t("business.dossier.row.no_data")} turns={turns} size={size} /> : null}
  </div>;
}
