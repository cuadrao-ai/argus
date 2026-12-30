"use client";

import { InvoiceDate, InvoiceMoney, useInvoiceWords } from "./InvoiceDocument";
import type { CustomerRow } from "./CustomersView";
import { customerActivity, customerRecentActivity, type BusinessCustomer } from "./customer-preview-model";
import SampleInvoiceBadge from "./SampleInvoiceBadge";
import { invoicePieceShown } from "./invoice-hidden-pieces";
import type { InvoicePreview } from "./invoice-preview-model";
import { nextCustomerSchedule, nextOccurrence, type InvoiceSchedule } from "./schedule-preview-model";
import styles from "./invoicing-preview.module.css";

type Sample = { customer: BusinessCustomer; invoices: InvoicePreview[]; schedules: InvoiceSchedule[] };
const nextFor = ({ customer, schedules }: Sample) => customer.status === "active" ? nextCustomerSchedule(schedules, customer.id) : undefined;

/** One sample customer as the list draws it, from the sample's own invoices, payments and schedules. */
export function sampleCustomerRow(sample: Sample, word: (key: string) => string): CustomerRow {
  const { latest, lastInvoice, lastPayment } = customerRecentActivity(sample.customer, sample.invoices);
  const next = nextFor(sample);
  return {
    customer: sample.customer,
    moments: {
      last_activity: latest ? { date: latest.date, detail: word(`activity_${latest.kind}`) } : null,
      last_invoice: lastInvoice ? { date: lastInvoice.issuedOn, detail: lastInvoice.reference } : null,
      last_payment: lastPayment ? { date: lastPayment.date, detail: <InvoiceMoney amount={lastPayment.amount} currency={lastPayment.currency} /> } : null,
      next_schedule: next ? { date: nextOccurrence(next), detail: word("schedules_mode_draft") } : null,
    },
  };
}

/** What the sample knows about one customer: its invoices, and the balance, the payments and the next schedule while their pieces show. */
export default function CustomerActivity({ onInvoice, onSchedule, ...sample }: Sample & { onInvoice: (id: string) => void; onSchedule: (id: string) => void }) {
  const { word } = useInvoiceWords();
  const activity = customerActivity(sample.invoices, sample.customer.id);
  const next = nextFor(sample);
  return <>
    {invoicePieceShown("balance") ? <section className={styles.customerSection}><h3>{word("customers_balance")}</h3><p className={styles.muted}>{word("customers_issued_only")}</p>{activity.totals.length ? activity.totals.map(group => <div key={group.currency}><h4>{group.currency}</h4><dl className={styles.facts}><div><dt>{word("adjusted_total")}</dt><dd><InvoiceMoney amount={group.total} currency={group.currency} /></dd></div><div><dt>{word("collected")}</dt><dd><InvoiceMoney amount={group.paid} currency={group.currency} /></dd></div><div><dt>{word(group.balance < 0 ? "credit_balance" : "balance")}</dt><dd><InvoiceMoney amount={Math.abs(group.balance)} currency={group.currency} /></dd></div></dl></div>) : <p className={styles.muted}>{word("customers_no_issued")}</p>}</section> : null}
    <section className={styles.customerSection}><h3>{word("customers_invoices")}</h3>{activity.invoices.length ? activity.invoices.map(invoice => <button className={styles.customerLinked} key={invoice.id} onClick={() => onInvoice(invoice.id)}><span>{invoice.reference}<small><InvoiceDate date={invoice.issuedOn} /></small></span><SampleInvoiceBadge invoice={invoice} /></button>) : <p className={styles.muted}>{word("customers_no_invoices")}</p>}</section>
    {invoicePieceShown("payments") ? <section className={styles.customerSection}><h3>{word("customers_payments")}</h3>{activity.payments.length ? <ul className={styles.paymentList}>{activity.payments.map(payment => <li key={`${payment.invoiceId}:${payment.id}`}><button className={styles.rowLink} onClick={() => onInvoice(payment.invoiceId)}>{payment.invoiceReference}<small><InvoiceDate date={payment.date} /> · {word(`method_${payment.method}`)}{payment.reference ? ` · ${payment.reference}` : ""}</small></button><InvoiceMoney amount={payment.amount} currency={payment.currency} /></li>)}</ul> : <p className={styles.muted}>{word("customers_no_payments")}</p>}</section> : null}
    {invoicePieceShown("schedules") ? <section className={styles.customerSection}><h3>{word("schedules_next")}</h3>{next ? <button className={styles.customerLinked} onClick={() => onSchedule(next.id)}><span>{next.name}<small>{word("schedules_mode_draft")}</small></span><InvoiceDate date={nextOccurrence(next)} /></button> : <p className={styles.muted}>{word("schedules_none_customer")}</p>}</section> : null}
  </>;
}
