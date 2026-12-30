"use client";

import { useId, useRef, useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { businessDay } from "@/lib/business-day";
import { MonthGrid, dayWithin, isoOf, monthOf, monthTitle } from "../foundation/DatePicker";
import { useInvoiceWords } from "./InvoiceDocument";
import styles from "./invoice-editor.module.css";

type CalendarProps = {
  /** The id of the days, where the focus goes for a date that is missing. */
  id?: string;
  value: string;
  min?: string;
  max?: string;
  invalid?: boolean;
  onChoose: (day: string) => void;
};
/** One month inside the form. It opens on the day that the invoice holds, or on the nearest one that can be chosen. */
export default function InvoiceCalendar({ id, value, min, max, invalid, onChoose }: CalendarProps) {
  const { t, locale } = useInvoiceWords(), title = useId(), day = useRef<HTMLButtonElement>(null);
  const [active, setActive] = useState(() => dayWithin(value || businessDay(), min, max)), { year, month } = monthOf(active);
  const turn = (step: 1 | -1) => <button type="button" className={`${styles.icon} rounded-full`} aria-label={t(`business.date_picker.${step === 1 ? "next" : "previous"}_month`)} onClick={() => setActive(isoOf(year, month + step, 1))}>{step === 1 ? <ChevronRight size={18} aria-hidden="true" /> : <ChevronLeft size={18} aria-hidden="true" />}</button>;
  return <div className={`${styles.calendar} rounded-surface`}>
    <div>{turn(-1)}<b id={title} aria-live="polite">{monthTitle({ year, month }, locale)}</b>{turn(1)}</div>
    <MonthGrid id={id} labelledBy={title} active={active} chosen={value} min={min} max={max} invalid={invalid} activeRef={day} onActive={setActive} onChoose={onChoose} />
  </div>;
}
