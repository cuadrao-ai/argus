"use client";

import Image from "next/image";
import { useTranslation } from "react-i18next";
import { useInlineIdentityImage } from "@/components/identity/useInlineIdentityImage";
import type { SavedInvoice } from "@/lib/business-invoices-api";
import type { InvoicePaper, InvoiceRepresentation } from "@/lib/invoice-representation";
import { BUSINESS_TIME_ZONE } from "@/lib/business-day";
import { currencySymbol } from "@/lib/money-entry";
import { formatAmount, formatDate } from "../business-format";
import { validIsoDate, type InvoicePreview } from "./invoice-preview-model";
import { formatCustomerTaxId } from "./customer-validation";
import css from "./invoice-paper.module.css";

export function useInvoiceWords() {
  const { t, i18n } = useTranslation();
  return { word: (key: string, values?: Record<string, string | number>) => t(`business.invoicing_preview.${key}`, values), t, locale: i18n.language };
}
export function InvoiceMoney({ amount, currency, numberOnly = false }: { amount: number; currency: string; numberOnly?: boolean }) {
  const { locale } = useInvoiceWords();
  return <span className="cuadrao-amount whitespace-nowrap tabular-nums">{numberOnly ? null : `${currencySymbol(currency)} `}{formatAmount((amount / 100).toFixed(2), currency, locale)}</span>;
}
export function InvoiceDate({ date }: { date: string }) {
  const { locale } = useInvoiceWords();
  return <>{validIsoDate(date) ? formatDate(new Date(`${date}T12:00:00Z`), locale, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }) : "-"}</>;
}

type PaperProps = {
  invoice: InvoicePreview; business: string; activeSection?: "customer" | "items" | "terms" | "review";
  representation?: InvoiceRepresentation | null; format?: InvoicePaper;
  connection?: { amounts: SavedInvoice["amounts"]; representation?: InvoiceRepresentation | null };
};
function fiscalDate(value: string) {
  return value.replace(/^(\d{4})-(\d{2})-(\d{2})$/, "$3-$2-$1");
}
const stampClock = new Intl.DateTimeFormat("en-GB", { timeZone: BUSINESS_TIME_ZONE,
  year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });
function signedDate(value: string) {
  if (!/(?:Z|[+-]\d{2}:\d{2})$/.test(value)) return value;
  const instant = new Date(value);
  if (Number.isNaN(instant.getTime())) return value;
  const parts = Object.fromEntries(stampClock.formatToParts(instant).map(p => [p.type, p.value]));
  return `${parts.day}-${parts.month}-${parts.year} ${parts.hour}:${parts.minute}:${parts.second}`;
}
function Fact({ label, value, date = false }: { label: string; value: string | null | undefined; date?: boolean }) {
  if (!value) return null;
  return <div className={css.fact}><dt>{label}</dt><dd>{date ? <time dateTime={value}>{fiscalDate(value)}</time> : value}</dd></div>;
}
export default function InvoiceDocument({ invoice, business, activeSection, representation, format = "letter", connection }: PaperProps) {
  const { word, t, locale } = useInvoiceWords();
  const paperWord = (key: string) => t(`business.invoice_print.${key}`);
  const r = representation ?? connection?.representation ?? (!connection && !activeSection ? invoice.samplePaper : undefined);
  const sellerName = r ? r.seller.trade_name || r.seller.legal_name : business;
  const place = [r?.seller.municipality_name, r?.seller.province_name].filter(Boolean).join(", ");
  const logo = useInlineIdentityImage(r?.seller.logo_url);
  const amount = (value?: string | null) => value ? formatAmount(value, r?.currency ?? invoice.currency, locale) : "-";
  const buyer = r?.buyer ?? { name: invoice.customer.name, address: invoice.customer.address, tax_id: invoice.customer.taxId };
  const taxID = buyer.tax_id.trim();
  const buyerId = !r ? formatCustomerTaxId(taxID) : taxID;
  const buyerLabel = taxID.replace(/[ -]/g, "").length === 11 ? "document_customer_ced" : "document_customer_rnc";
  const lines = r?.lines ?? invoice.items.map(item => ({ description: item.description, quantity: item.quantity, unit_measure: item.unitMeasure,
    unit_price: item.price, discount: item.discount ?? "", rate: item.tax, tax: null, indicator: null, net: "" }));
  const totals = r?.totals ?? connection?.amounts;
  const discount = Boolean(totals?.discount && !/^0+(?:[.]0+)?$/.test(totals.discount));
  const columns = [
    ["quantity", word("quantity")], ["description", word("description")], ["unit", t("business.invoicing.unit_43")],
    ["price", word("price")], ...(discount ? [["discount", word("discount")]] : []),
    ["tax", t("business.invoicing.tax_rate")], ["net", paperWord("value")],
  ];
  const proof = r?.verification;
  const customerVisible = !r || !!(buyer.name || buyer.tax_id || buyer.address);
  const due = r ? r.due_on : invoice.dueOn;
  return <article className={css.paper} data-invoice-paper={format} data-encf={r?.number ?? undefined} data-print-issued={proof ? "true" : undefined}
    data-editing={activeSection === "review" || undefined} data-testid="invoice-customer-document">
    <header className={css.head}>
      <div className={css.issuer}>
        {logo && <Image unoptimized src={logo} alt="" width={112} height={48} className={css.logo} />}
        <h2>{sellerName}</h2>
        {r?.seller.legal_name && r.seller.legal_name !== sellerName && <p>{r.seller.legal_name}</p>}
        {r?.seller.branch && <p>{r.seller.branch}</p>}
        {r?.seller.address && <p>{r.seller.address}</p>}
        {place && <p>{place}</p>}
        {r?.seller.rnc && <strong>{word("document_customer_rnc", { id: r.seller.rnc })}</strong>}
      </div>
      <div className={css.type}>
        {!proof && <p className={css.eyebrow}>{!r && connection ? invoice.reference : word("preview")}</p>}
        <h3>{paperWord(`title_${r?.document_type ?? invoice.documentType}`)}</h3>
        <dl><Fact label={paperWord("number")} value={r?.number} /><Fact label={paperWord("sequence_expiry")} value={r?.sequence_expires_on} date /></dl>
      </div>
    </header>
    <dl className={css.terms} data-editing={activeSection === "terms" || undefined}>
      <Fact label={word("issue_date")} value={r ? r.issued_on : invoice.issuedOn} date />
      <Fact label={word("due_date")} value={due} date />
      <Fact label={t("business.invoicing.payment_type")} value={r ? t(`business.invoicing.${r.payment_type}`) : null} />
      <Fact label={word("currency")} value={r?.currency ?? invoice.currency} />
    </dl>
    {customerVisible && <section className={css.buyer} data-invoice-buyer="true" data-editing={activeSection === "customer" || undefined}>
      <p className={css.eyebrow}>{word("bill_to")}</p>
      {buyer.name || !r ? <strong>{buyer.name || word("customer_placeholder")}</strong> : null}
      {taxID && <p>{r || /^(?:\d{9}|\d{11})$/.test(taxID.replace(/[ -]/g, "")) ? word(buyerLabel, { id: buyerId }) : taxID}</p>}
      {!r && invoice.customer.email.trim() && <p>{invoice.customer.email}</p>}
      {buyer.address && <p>{buyer.address}</p>}
    </section>}
    <div data-editing={activeSection === "items" || undefined} className={css.lineArea}>
      <table className={css.lines} aria-label={word("description")}><thead><tr>{columns.map(([key, label]) => <th key={key} scope="col" data-cell={key}>{label}</th>)}</tr></thead>
        <tbody>{lines.map((item, index) => {
          const values = [item.quantity || "-", item.description || word("item_placeholder"),
            item.unit_measure === 19 ? t("business.invoicing.unit_19") : item.unit_measure === 43 ? t("business.invoicing.unit_43") : "-",
            amount(item.unit_price), ...(discount ? [amount(item.discount)] : []), amount(item.tax), amount(item.net)];
          return <tr key={index}>{columns.map(([key, label], column) => <td key={key} data-cell={key}>
            <small aria-hidden="true">{label}</small>{key === "description" && item.indicator === 4 && <abbr title={t("business.invoicing.exempt")} className={css.exempt}>E</abbr>}{values[column]}</td>)}</tr>;
        })}</tbody>
      </table>
    </div>
    <div className={css.bottom}>
      <dl className={css.documentTotals}>
        <Fact label={word("subtotal")} value={amount(totals?.subtotal)} />
        {discount && <Fact label={word("discount")} value={amount(totals?.discount)} />}
        {r && <><Fact label={t("business.invoicing.taxable")} value={amount(r.totals.taxable)} />
          <Fact label={t("business.invoicing.exempt")} value={amount(r.totals.exempt)} /></>}
        {r?.tax_buckets?.map(bucket => <Fact key={bucket.indicator} label={`${t("business.invoicing.tax_rate")} ${bucket.rate}%`} value={amount(bucket.tax)} />)}
        <Fact label={t("business.invoicing.tax_rate")} value={amount(totals?.tax)} />
        <div className={css.grand}><dt>{word("document_total")}</dt><dd>{currencySymbol(r?.currency ?? invoice.currency)} {amount(totals?.total)}</dd></div>
      </dl>
      <aside className={css.proof} data-verification={proof ? "signed" : "empty"}>
        {proof && <><a className={css.stampLink} href={proof.qr_url} target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer">
          <Image unoptimized src={proof.qr_data_url} alt={paperWord("qr")} width={128} height={128} className={css.qr} /></a>
          <dl><Fact label={paperWord("security")} value={proof.security_code} /><div className={css.fact}><dt>{paperWord("signed")}</dt><dd><time dateTime={proof.signed_on}>{signedDate(proof.signed_on)}</time></dd></div></dl></>}
      </aside>
    </div>
    {!r && [ ["instructions", invoice.instructions], ["terms", invoice.terms], ["notes", invoice.notes] ].map(([key, value]) =>
      value && <section key={key} className={css.note}><strong>{word(key)}</strong><p>{value}</p></section>)}
  </article>;
}

// An archived fiscal PDF comes from the server. This action prints only the visible signed
// representation, in its selected format. It never computes or signs a document.
export function printInvoiceDocument(title: string, printArchivedLetter?: () => void, scope: ParentNode | null = document) {
  const candidates = Array.from(scope?.querySelectorAll<HTMLElement>('[data-testid="invoice-customer-document"][data-print-issued="true"]') ?? []);
  if (candidates.length !== 1 || candidates[0].dataset.encf !== title) return false;
  const source = candidates[0];
  const popup = window.open("", "_blank", "width=820,height=900");
  if (!popup) return false;
  popup.opener = null;
  const target = popup.document;
  target.title = title;
  target.documentElement.lang = source.closest<HTMLElement>("[lang]")?.lang || document.documentElement.lang;
  for (const sheet of Array.from(document.styleSheets)) {
    try {
      const local = target.createElement("style");
      local.textContent = Array.from(sheet.cssRules, rule => rule.cssText).join("\n");
      target.head.append(local);
    } catch { /* Cross-origin styles never describe this local template. */ }
  }
  target.body.dataset.invoicePrint = "true";
  target.body.style.margin = "0";
  const page = source.cloneNode(true) as HTMLElement;
  target.body.append(page);
  void Promise.all([target.fonts.ready, ...Array.from(target.images, img => img.decode())]).then(() => {
    if (popup.closed) return;
    if (page.dataset.invoicePaper === "letter") {
      const ruler = target.createElement("div");
      ruler.style.cssText = "position:absolute;visibility:hidden;height:11in";
      target.body.append(ruler);
      const continued = page.getBoundingClientRect().height > ruler.getBoundingClientRect().height;
      ruler.remove();
      if (continued) {
        // A continued fiscal sheet needs page-specific subtotals. Only the archived
        // signed representation knows them; this component never reproduces its math.
        popup.close(); printArchivedLetter?.(); return;
      }
    }
    // CSS has no automatic roll length. Tell the driver the measured height of this
    // receipt instead of silently printing a 58 mm drawing on a letter-sized page.
    if (page.dataset.invoicePaper === "thermal80" || page.dataset.invoicePaper === "thermal58") {
      const size = target.createElement("style");
      const width = page.dataset.invoicePaper === "thermal80" ? 80 : 58;
      size.textContent = `@page invoiceRoll {size:${width}mm ${Math.ceil(page.getBoundingClientRect().height + 1)}px;margin:0}`;
      target.head.append(size);
    }
    popup.focus(); popup.print();
  }).catch(() => popup.close());
  return true;
}
