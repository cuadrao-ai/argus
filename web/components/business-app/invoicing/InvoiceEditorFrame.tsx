"use client";

import type { ReactNode } from "react";
import AdaptivePanel from "@/components/ui/AdaptivePanel";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import DossierDocument from "../dossier/DossierDocument";
import { useInvoiceWords } from "./InvoiceDocument";
import PanelFooter from "./PanelFooter";
import { EDITOR_STEPS, type EditorStep } from "./invoice-words";
import styles from "./invoice-editor.module.css";

function Progress({ step }: { step: EditorStep }) {
  const { word } = useInvoiceWords();
  const current = EDITOR_STEPS.indexOf(step) + 1, total = EDITOR_STEPS.length;
  return <div role="progressbar" aria-label={word("create")} aria-valuemin={1} aria-valuemax={total} aria-valuenow={current} aria-valuetext={word("editor_step_count", { current, total, name: word(`editor_step_${step}`) })} className={`${styles.progress} max-desktop:bg-white dark:max-desktop:bg-[#1f2225]`}>
    {EDITOR_STEPS.map((name, index) => <i key={name} className="rounded-full" data-passed={index < current || undefined} />)}
  </div>;
}

type FrameProps = {
  step: EditorStep;
  source: "connected" | "preview";
  busy?: boolean;
  /** On a computer the invoice is beside the form while the panel is wide. */
  wide: boolean;
  onWide: (wide: boolean) => void;
  onBack: (() => void) | null;
  onClose: () => void;
  /** The buttons of the foot. `keep` stays at the left. */
  foot: { keep?: ReactNode; buttons: ReactNode } | null;
  paper: ReactNode;
  children: ReactNode;
};
/** Crear factura around its step: a sheet with one button on a phone, and the form beside its invoice on a computer. */
export default function InvoiceEditorFrame({ step, source, busy, wide, onWide, onBack, onClose, foot, paper, children }: FrameProps) {
  const { word, t } = useInvoiceWords();
  const { isBelowDesktop: sheet } = useResponsiveLayout();
  const own = { "data-testid": "invoice-editor", "data-invoice-source": source, "aria-busy": busy || undefined };
  const buttons = foot ? <PanelFooter more={foot.keep}>{foot.buttons}</PanelFooter> : null;
  return <AdaptivePanel title={word("create")} titleClassName="pl-3.5" width="lg" snaps={["full"]} closeLabel={t("common.close")} onClose={onClose}
    headerBack={onBack ? { label: t("common.back"), onBack } : undefined} footer={sheet ? buttons : undefined}
    expansion={{ expanded: wide, onToggle: () => onWide(!wide), expandLabel: word("expand_editor"), collapseLabel: word("collapse_editor") }}>
    {sheet ? <section {...own} className={styles.sheet}><Progress step={step} />{children}</section>
      : <section {...own} className={styles.drawer} data-expanded={wide}>
        <div className={styles.column}>
          <Progress step={step} />
          <div className={`argus-thin-scrollbar overflow-y-auto ${styles.body}`}>{children}</div>
          {buttons ? <div className={styles.foot}>{buttons}</div> : null}
        </div>
        {wide ? <aside aria-label={word("preview")} className={styles.paper}><DossierDocument><div className={styles.page}>{paper}</div></DossierDocument></aside> : null}
      </section>}
  </AdaptivePanel>;
}
