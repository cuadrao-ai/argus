"use client";

import { useState } from "react";
import { SlidersHorizontal } from "lucide-react";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import RecordsPreviewPopover from "../transacciones/RecordsPreviewPopover";
import { RecordsRowHeightChoices, RecordsSettingsChoices } from "../transacciones/RecordsSettingsPreview";
import type { Density } from "../transacciones/table-density";
import styles from "../transacciones/records-filter-preview.module.css";
import { useInvoiceWords } from "./InvoiceDocument";

type Props<S extends string> = {
  /** Asked when the menu opens: whether the list draws cards, which have no row height. */
  inCards?: () => boolean;
  density: Density; onDensity: (density: Density) => void; sort: S; sorts: readonly S[]; onSort: (sort: S) => void;
};

/** The invoice list's settings: the Registros settings menu, holding the row height and the order. */
export default function InvoiceListSettings<S extends string>(props: Props<S>) {
  const { t } = useInvoiceWords();
  return <RecordsPreviewPopover iconOnly label={t("business.transactions.density.options")} icon={<SlidersHorizontal size={18} aria-hidden="true" />} width={440}>
    {() => <Settings {...props} />}
  </RecordsPreviewPopover>;
}

function Settings<S extends string>({ inCards, density, onDensity, sort, sorts, onSort }: Props<S>) {
  const { word, t } = useInvoiceWords();
  const [cards] = useState(() => inCards?.() ?? false);
  const [tab, setTab] = useState<"height" | "sort">(cards ? "sort" : "height");
  const height = t("business.transactions.layout.settings.height");
  return <div className={styles.settings}>
    {cards ? null : <SegmentedControl label={t("business.transactions.density.options")} value={tab} onChange={setTab} segments={[{ key: "height", label: height }, { key: "sort", label: word("sort") }]} fill />}
    {tab === "height"
      ? <section aria-label={height}><RecordsRowHeightChoices value={density} onChange={onDensity} /></section>
      : <section aria-label={word("sort")}><RecordsSettingsChoices name="invoice-list-sort" value={sort} choices={sorts.map(key => ({ key, label: word(key) }))} onChange={onSort} /></section>}
  </div>;
}
