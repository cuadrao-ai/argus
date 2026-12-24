"use client";

import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import { useInvoiceWords } from "./InvoiceDocument";

/** Facturación's name above its switch on a phone; from the tablet stop up the top bar holds it. */
export default function InvoicingPhoneTitle() {
  const { word } = useInvoiceWords();
  const { isBelowTablet: phone } = useResponsiveLayout();
  return phone ? <h2 className="mb-5 font-display text-[26px] font-medium tracking-tight text-black dark:text-white">{word("title")}</h2> : null;
}
