"use client";

import { useInvoiceWords } from "./InvoiceDocument";
import { StageBadge } from "./InvoiceRecordPanel";
import { invoicePieceShown } from "./invoice-hidden-pieces";
import { invoiceStage, invoiceState, type InvoicePreview } from "./invoice-preview-model";
import styles from "./invoicing-preview.module.css";

/** The state of a sample invoice: its stage, as the connected screens say it. An issued one says what payments and corrections know of it only while their pieces show. */
export default function SampleInvoiceBadge({ invoice }: { invoice: InvoicePreview }) {
  const { word } = useInvoiceWords();
  const state = invoiceState(invoice);
  if (invoice.issuance !== "issued" || !invoicePieceShown(state === "void" ? "corrections" : "payments")) return <StageBadge stage={invoiceStage(invoice)} />;
  return <span className={styles.badge} data-state={state}>{word(`state_${state}`)}</span>;
}
