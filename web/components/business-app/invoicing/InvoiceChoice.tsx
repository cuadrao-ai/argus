"use client";

import type { ReactNode } from "react";
import { SegmentedControl, type Segment } from "@/components/ui/SegmentedControl";
import { fieldLabelClass } from "@/components/ui/form-field";
import InvoiceNote from "./InvoiceNote";
import styles from "./invoice-editor.module.css";

type ChoiceProps<K extends string> = {
  id: string;
  label: string;
  /** The label is only a name for who does not see the buttons. */
  bare?: boolean;
  segments: readonly Segment<K>[];
  /** An answer that no button offers marks none of them. */
  value: string | null;
  onChange: (value: K) => void;
  /** A save runs, so nothing changes. */
  locked: boolean;
  error?: string | null;
  note?: ReactNode;
};
/** One question with a few answers side by side. */
export default function InvoiceChoice<K extends string>({ id, label, bare = false, segments, value, onChange, locked, error, note }: ChoiceProps<K>) {
  const said = error || note, noteId = `${id}-note`;
  return <div id={id} className={styles.question}>
    {bare ? null : <span aria-hidden="true" className={`${fieldLabelClass} mb-2`}>{label}</span>}
    <SegmentedControl fill label={label} segments={segments} value={segments.find(segment => segment.key === value)?.key ?? null} onChange={onChange} readOnly={locked} invalid={Boolean(error)} describedBy={said ? noteId : undefined} />
    {said ? <InvoiceNote id={noteId} tone={error ? "error" : "quiet"}>{said}</InvoiceNote> : null}
  </div>;
}
