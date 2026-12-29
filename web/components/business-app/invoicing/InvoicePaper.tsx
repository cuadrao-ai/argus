"use client";

import { Pencil } from "lucide-react";
import { SavedIdentityMark } from "@/components/identity/IdentityMark";
import { BUSINESS_TIME_ZONE } from "@/lib/business-day";
import { useBusiness } from "../BusinessWorkspace";
import { formatBusinessName, formatDay, UNKNOWN_VALUE } from "../business-format";
import { FOCUS_RING } from "../foundation/presentation";
import { domesticTaxIdKind, formatCustomerTaxId } from "./customer-validation";
import { InvoiceAmount, InvoiceDate, useInvoiceWords } from "./InvoiceDocument";
import type { Paper } from "./invoice-paper";
import styles from "./invoice-paper.module.css";
import { quantityText } from "./invoice-units";

type PaperPart = "customer" | "items" | "terms";
/** `active` is what a person works on now, marked with green corners. With `onEdit` each part has its pencil. `room` is the same sheet with the amounts that showed last, given only while `paper` has none: «-» takes their place. */
export type InvoicePaperProps = { paper: Paper; room?: Paper | null; active?: PaperPart | "review"; onEdit?: (part: PaperPart) => void };

/** The columns have room for amounts below this one. With a longer amount every line is written as on a phone, at any width. */
const TOO_LONG_FOR_COLUMNS = 10_000_000;
const signatureTime = new Intl.DateTimeFormat("en-GB", { timeZone: BUSINESS_TIME_ZONE, dateStyle: "short", timeStyle: "medium" });
/** «22-12-2026 11:27:53» in both languages, as the DGII writes it. */
const signedOn = (instant: string) => signatureTime.format(new Date(instant)).replaceAll("/", "-").replace(",", "");

function Facts({ of }: { of: string[] }) {
  return of.map((fact, index) => fact.trim() ? <p key={index}>{fact}</p> : null);
}
function Text({ title, text }: { title: string; text: string }) {
  return text.trim() ? <section className={styles.part}><p className={styles.label}>{title}</p><p className={styles.text}>{text}</p></section> : null;
}

/** An invoice as a sheet: the live copy beside the form, the review and the open invoice. It draws `paper` and calculates nothing. */
export default function InvoicePaper({ paper, room = null, active, onEdit }: InvoicePaperProps) {
  const { word, t, locale } = useInvoiceWords(), { chosen } = useBusiness();
  const { seller, buyer, verification } = paper;
  const name = formatBusinessName(seller.name, t("business.overview.title")), itbis = t("business.terms.itbis");
  const amount = (value: string | null, was: string | null = null) => <InvoiceAmount numberOnly amount={value} was={was} currency={paper.currency} />;
  const typed = (text: string, example: string) => text.trim() ? text : <span className={styles.faint}>{example}</span>;
  const taxId = (value: string) => { const kind = domesticTaxIdKind(value); return kind ? `${t(`business.dgii.tax_id_${kind}`)} ${formatCustomerTaxId(value)}` : value; };
  const part = (id: PaperPart) => ({ className: styles.part, "data-part": id, "data-active": active === id || undefined });
  const pencil = (id: PaperPart, label: string) => onEdit ? <button type="button" aria-label={label} className={`${styles.pencil} rounded-full ${FOCUS_RING}`} onClick={() => onEdit(id)}><Pencil size={17} aria-hidden="true" /></button> : null;
  const summed = room ?? paper;
  const subtotals = [
    { label: t("business.invoicing.subtotal_taxable"), value: summed.taxable }, { label: t("business.invoicing.subtotal_exempt"), value: summed.exempt },
    ...summed.taxes.map(({ rate, tax }) => ({ label: `${itbis} ${rate}%`, value: tax })),
  ];

  return <article className={`${styles.sheet} rounded-surface`} aria-label={word("invoice")} data-testid="invoice-paper" data-active={active === "review" || undefined}>
    <header className={styles.head}>
      <div className={styles.seller}>
        <SavedIdentityMark scope={`business:${chosen?.space_id ?? ""}`} name={name} business size={36} />
        <div data-bare={!(seller.legalName || seller.rnc || seller.address) || undefined}><strong>{name}</strong><Facts of={[seller.legalName === name ? "" : seller.legalName, taxId(seller.rnc), seller.address]} /></div>
      </div>
      <div className={styles.kind}>
        <strong>{t(`business.invoicing.document_${paper.documentType}`)}</strong>
        <Facts of={[paper.number ? t("business.invoicing.encf", { number: paper.number }) : word("state_draft"), paper.expiresOn ? t("business.invoicing.valid_until", { date: formatDay(paper.expiresOn, locale) }) : ""]} />
      </div>
    </header>
    <div className={styles.pair}>
      <section {...part("customer")}>
        <p className={styles.label}>{word("customer")}</p>
        <strong>{typed(buyer.name, word("customer_placeholder"))}</strong>
        <Facts of={[taxId(buyer.taxId), buyer.email, buyer.address]} />
        {pencil("customer", word("customers_edit"))}
      </section>
      <section {...part("terms")}>
        <dl className={styles.terms}>
          <div><dt>{t("business.dossier.row.date")}</dt><dd><InvoiceDate date={paper.issuedOn} /></dd></div>
          <div><dt>{t("business.dossier.section.payment")}</dt><dd>{paper.paymentType ? t(`business.invoicing.${paper.paymentType}`) : UNKNOWN_VALUE}</dd></div>
          {paper.dueOn === null ? null : <div><dt>{word("due_short")}</dt><dd><InvoiceDate date={paper.dueOn} /></dd></div>}
        </dl>
        {pencil("terms", t("business.invoicing.edit_terms"))}
      </section>
    </div>
    <section {...part("items")} data-columns={summed.lines.every(line => Number(line.net) < TOO_LONG_FOR_COLUMNS) || undefined}>
      <p className={`${styles.label} ${styles.narrow}`}>{word("editor_step_items")}</p>
      <div role="table" aria-label={word("editor_step_items")} className={styles.lines}>
        <div role="row" className={styles.columns}>{[word("description"), word("quantity"), word("price"), itbis, word("amount")].map(column => <span key={column} role="columnheader">{column}</span>)}</div>
        {paper.lines.map(line => { const was = room?.lines.find(({ key }) => key === line.key); return <div key={line.key} role="row" className={styles.line}>
          <div role="cell" className={styles.what}>
            <span>{line.exempt ? <abbr title={t("business.invoicing.exempt")}>E</abbr> : null}{typed(line.description, word("item_placeholder"))}</span>
            {line.discount === null ? null : <small>{word("discount")} {amount(line.discount)}</small>}
          </div>
          <div className={styles.count}>
            <span role="cell">{quantityText(t, line.quantity, line.unit)}</span><span className={styles.narrow}> × </span><span role="cell">{amount(line.price)}</span>
            <span role="cell" data-unknown={(line.tax ?? was?.tax ?? null) === null || undefined}><span className={styles.narrow}> · {itbis}{"\u00a0"}</span>{amount(line.tax, was?.tax)}</span>
          </div>
          <div role="cell" className={styles.net}>{amount(line.net, was?.net)}</div>
        </div>; })}
      </div>
      <div className={styles.sum}>
        <dl className={styles.totals}>
          {subtotals.map(({ label, value }) => value === null ? null : <div key={label}><dt>{label}</dt><dd>{room ? amount(null, value) : amount(value)}</dd></div>)}
          <div className={styles.total}><dt>{word("document_total")}</dt><dd><InvoiceAmount amount={paper.total} was={room?.total} currency={paper.currency} /></dd></div>
        </dl>
        {verification ? <div className={styles.seal}>
          {/* eslint-disable-next-line @next/next/no-img-element -- The server sends the picture inside the invoice. */}
          <img src={verification.picture} alt={t("business.invoicing.qr_code")} className="rounded-item" />
          <Facts of={[t("business.invoicing.security_code", { code: verification.code }), t("business.invoicing.signed_on", { date: signedOn(verification.signedOn) })]} />
        </div> : null}
      </div>
      {pencil("items", t("business.dossier.edit"))}
    </section>
    <Text title={word("instructions")} text={paper.instructions} />
    <Text title={word("terms")} text={paper.terms} />
    <Text title={t("business.dossier.note.title")} text={paper.notes} />
    <p className={styles.powered}>{word("document_powered_by")}</p>
  </article>;
}
