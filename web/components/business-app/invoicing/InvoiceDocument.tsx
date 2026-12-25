"use client";

import type { PrintedInvoice, SavedInvoice } from "@/lib/business-invoices-api";
import { useTranslation } from "react-i18next";
import { formatAmount, formatBusinessName, formatDate } from "../business-format";
import { currencySymbol } from "@/lib/money-entry";
import { SavedIdentityMark } from "@/components/identity/IdentityMark";
import { useBusiness } from "../BusinessWorkspace";
import { BusinessMark } from "../BusinessSwitcher";
import { invoiceAmounts, invoiceSettlement, validIsoDate, type InvoicePreview } from "./invoice-preview-model";
import { domesticTaxIdKind, formatCustomerTaxId } from "./customer-validation";
import styles from "./invoicing-preview.module.css";

export function useInvoiceWords() {
  const { t, i18n } = useTranslation();
  return { word: (key: string, values?: Record<string, string | number>) => t(`business.invoicing_preview.${key}`, values), t, locale: i18n.language };
}
/** A number is cents; a string is the server's exact amount. */
export function InvoiceMoney({ amount, currency, numberOnly = false }: { amount: number | string; currency: string; numberOnly?: boolean }) {
  const { locale } = useInvoiceWords();
  return <span className="cuadrao-amount whitespace-nowrap tabular-nums">{numberOnly ? null : `${currencySymbol(currency)} `}{formatAmount(typeof amount === "string" ? amount : (amount / 100).toFixed(2), currency, locale)}</span>;
}
export function InvoiceDate({ date }: { date: string }) {
  const { locale } = useInvoiceWords();
  return <>{validIsoDate(date) ? formatDate(new Date(`${date}T12:00:00Z`), locale, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }) : "-"}</>;
}
/** A real invoice shows the server's amounts, and `seller` once the server printed its copy: that copy has the name that goes out. */
export type DocumentConnection = { amounts: SavedInvoice["amounts"]; lines?: readonly { id: string; net: string }[]; seller?: PrintedInvoice["seller"] };
export default function InvoiceDocument({ invoice, business, activeSection, connection }: { connection?: DocumentConnection; invoice: InvoicePreview; business: string; activeSection?: "customer" | "items" | "terms" | "review" }) {
  const { word, t } = useInvoiceWords();
  const { chosen } = useBusiness();
  const name = connection?.seller ? formatBusinessName(connection.seller.trade_name, t("business.overview.title")) : business;
  const amount = connection ? null : invoiceSettlement(invoice);
  const taxId = invoice.customer.taxId.trim();
  const taxKind = domesticTaxIdKind(taxId);
  const taxLabel = taxKind ? taxKind === "rnc" ? "document_customer_rnc" : "document_customer_ced" : null;
  const taxDisplay = taxLabel ? word(taxLabel, { id: formatCustomerTaxId(taxId) }) : invoice.customer.taxId;

  return <article className={styles.document} data-editing={activeSection === "review" || undefined} data-testid="invoice-customer-document">
    <header className={styles.documentHeader}><div><div className={styles.issuer}><SavedIdentityMark scope={`business:${chosen?.space_id ?? ""}`} name={name} business fallback={<BusinessMark />} /><h2>{name}</h2></div>{connection ? connection.seller ? <><p>{connection.seller.legal_name}</p><p>{word("document_customer_rnc", { id: formatCustomerTaxId(connection.seller.rnc) })}</p></> : null : <p>{word("sample_document")}</p>}</div><div><strong>{word("invoice")}</strong><p>{invoice.reference}</p></div></header>
    <section className={styles.documentFacts}><div className={styles.documentCustomer} data-editing={activeSection === "customer" || undefined}>
      <p className={styles.documentLabel}>{word("bill_to")}</p>
      <strong>{invoice.customer.name || word("customer_placeholder")}</strong>
      {taxId ? <p>{taxDisplay}</p> : null}
      {invoice.customer.email.trim() ? <p>{invoice.customer.email}</p> : null}
      {invoice.customer.address.trim() ? <p className={styles.customerAddress}>{invoice.customer.address}</p> : null}
    </div><dl data-editing={activeSection === "terms" || undefined}><dt>{word("issue_date")}</dt><dd><InvoiceDate date={invoice.issuedOn} /></dd><dt>{word("due_date")}</dt><dd><InvoiceDate date={invoice.dueOn} /></dd><dt>{word("currency")}</dt><dd>{invoice.currency}</dd></dl></section>
    <div className={styles.documentItems} data-editing={activeSection === "items" || undefined}>{invoice.items.map(item => <div key={item.id}><span>{item.description || word("item_placeholder")}<small>{item.quantity || "0"} × {connection && item.price ? <InvoiceMoney numberOnly amount={item.price} currency={invoice.currency} /> : item.price || "0.00"}</small></span><span>{(() => { const line = connection ? connection.lines?.find(line => line.id === item.id)?.net : invoiceAmounts({ items: [item], payments: [] })?.total; return line === undefined ? "-" : <InvoiceMoney amount={line} currency={invoice.currency} />; })()}</span></div>)}</div>
    <dl className={styles.documentTotals}>{(["subtotal", ...(amount?.discount || connection?.amounts && connection.amounts.discount !== "0.00" ? ["discount" as const] : []), "tax", "total"] as const).map(key => <div key={key}><dt>{word(key === "tax" ? "tax_amount" : key === "total" ? "document_total" : key)}</dt><dd>{connection ? connection.amounts ? <InvoiceMoney amount={key === "discount" ? `-${connection.amounts[key]}` : connection.amounts[key]} currency={invoice.currency} /> : "-" : amount ? <InvoiceMoney amount={key === "discount" ? -amount[key] : amount[key]} currency={invoice.currency} /> : "-"}</dd></div>)}</dl>
    {invoice.issuance === "issued" && amount ? <dl className={styles.documentTotals}>{amount.credited > 0 ? <div><dt>{word("confirmed_credits")}</dt><dd><InvoiceMoney amount={amount.credited} currency={invoice.currency} /></dd></div> : null}{amount.debited > 0 ? <div><dt>{word("confirmed_debits")}</dt><dd><InvoiceMoney amount={amount.debited} currency={invoice.currency} /></dd></div> : null}<div><dt>{word("collected")}</dt><dd><InvoiceMoney amount={amount.paid} currency={invoice.currency} /></dd></div><div><dt>{word(amount.balance < 0 ? "credit_balance" : "balance")}</dt><dd><InvoiceMoney amount={Math.abs(amount.balance)} currency={invoice.currency} /></dd></div></dl> : null}
    {invoice.instructions ? <section data-editing={activeSection === "terms" || undefined}><h3>{word("instructions")}</h3><p className={styles.multiline}>{invoice.instructions}</p></section> : null}
    {invoice.terms ? <section data-editing={activeSection === "terms" || undefined}><h3>{word("terms")}</h3><p className={styles.multiline}>{invoice.terms}</p></section> : null}
    {invoice.notes ? <section data-editing={activeSection === "items" || undefined}><h3>{word("notes")}</h3><p className={styles.multiline}>{invoice.notes}</p></section> : null}
    <footer className={styles.documentFooter}>{word("document_powered_by")}</footer>
  </article>;
}

export function printInvoiceDocument(title: string) {
  const source = document.querySelector('[data-testid="invoice-customer-document"]');
  if (!source) return false;
  const popup = window.open("", "_blank", "width=820,height=900");
  if (!popup) return false;
  popup.opener = null;
  popup.document.title = title;
  const style = popup.document.createElement("style");
  style.textContent = "body{font:14px system-ui;color:#172b26;padding:32px}article{max-width:700px;margin:auto}header{display:flex;justify-content:space-between;border-bottom:1px solid #ddd;padding-bottom:24px}section{margin:24px 0}dl div{display:flex;justify-content:space-between;padding:8px 0}small{display:block;color:#56635e}dd{margin:0}p{white-space:pre-wrap}footer{border-top:1px solid #ddd;padding-top:13px;color:#56635e;font-size:12px}button{display:none}@page{margin:20mm}";
  popup.document.head.append(style);
  popup.document.body.append(source.cloneNode(true));
  popup.print();
  return true;
}
