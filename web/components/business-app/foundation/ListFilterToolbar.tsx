import type { ReactNode } from "react";
import styles from "./list-filter-toolbar.module.css";

export function ListFilterToolbar({ children, chips, className, controlsClassName, controlsTestId, selecting, hidden }: {
  children: ReactNode;
  chips?: ReactNode;
  className?: string;
  controlsClassName?: string;
  controlsTestId?: string;
  selecting?: boolean;
  hidden?: boolean;
}) {
  return <div className={[styles.toolbar, className].filter(Boolean).join(" ")} data-list-filter-toolbar="" data-surface-block="toolbar" aria-hidden={hidden}>
    <div className={[styles.controls, controlsClassName].filter(Boolean).join(" ")} data-testid={controlsTestId} data-selecting={selecting}>
      {children}
    </div>
    {chips}
  </div>;
}

export function ListFilterChips({ children, testId }: { children: ReactNode; testId?: string }) {
  return <div className={styles.chips} data-testid={testId}>{children}</div>;
}
