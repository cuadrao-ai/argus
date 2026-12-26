"use client";

import { useEffect, useEffectEvent, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { ChevronDown, Plus, Trash2 } from "lucide-react";
import emailAddress from "@cuadrao/shared/email-address.json";
import limits from "@cuadrao/shared/invoice-text-limits.json";
import { FormField, useFieldChecks, type FieldRules } from "@/components/ui/FormField";
import InvoiceDateField from "./InvoiceDateField";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import { fieldClass, fieldLabelClass } from "@/components/ui/form-field";
import { primaryButtonClass, quietButtonClass } from "../business-ui";
import { ToolbarPicker } from "../transacciones/RecordsToolbar";
import { useLeaveQuestion } from "../useLeaveQuestion";
import InvoiceDocument, { InvoiceMoney, useInvoiceWords } from "./InvoiceDocument";
import InvoiceEmailPreview from "./InvoiceEmailPreview";
import { CC_LINE_LENGTH, CURRENCIES, ONLY_IN_INVOICE, hundredths, invoiceAmounts, invoiceLineAmounts, invoiceEmailDraft, invoiceEmailErrors, invoiceDraftErrors, validDraft, type InvoiceItem, type InvoicePreview } from "./invoice-preview-model";
import type { DraftAmounts, InvoiceIssuer } from "@/lib/business-invoices-api";
import InvoiceEditorFrame from "./InvoiceEditorFrame";
import { InvoiceItemFiscalFields, InvoiceTermsFiscalFields } from "./InvoiceFiscalFields";
import InvoiceReviewStep, { ReviewPrimary, hasPrimary } from "./InvoiceReviewStep";
import { PanelButton } from "./PanelFooter";
import InvoicePaper from "./InvoicePaper";
import { paperFromCopy, paperFromDraft } from "./invoice-paper";
import { invoicePieceShown } from "./invoice-hidden-pieces";
import { EDITOR_STEPS, fieldReason, firstStepWith, needsBuyerTaxId, type EditorStep, type FieldStep } from "./invoice-words";
import type { Clock } from "./use-invoice-reads";
import type { ReviewView } from "./use-invoice-review";
import { useInvoiceIssuer } from "./use-invoice-issuer";
import { useLiveAmounts } from "./use-live-amounts";
import InvoiceCustomerStep from "./InvoiceCustomerStep";
import { CUSTOMER_FIELDS, type PhoneCheck } from "./CustomerFields";
import type { BusinessCustomer } from "./customer-preview-model";
import type { CustomerSearch } from "./use-customer-search";
import { invoicingErrorText } from "./customer-validation";
import frame from "./invoice-editor.module.css";
import styles from "./invoicing-preview.module.css";

/** On a phone the button gives way before the total does. */
const BESIDE_TOTAL = "max-tablet:min-w-min max-tablet:flex-[0_1_152px]!";
const stepForField = (key: string): FieldStep => ["id", ...CUSTOMER_FIELDS].includes(key) ? "customer" : ["issuedOn", "dueOn"].includes(key) ? "terms" : "items";

function fieldSnapshot(invoice: InvoicePreview): Record<string, unknown> {
  const fields: Record<string, unknown> = {
    customer_id: invoice.customer.id, "customer_input.name": invoice.customer.name, "customer_input.email": invoice.customer.email, "customer_input.tax_id": invoice.customer.taxId, "customer_input.address": invoice.customer.address, "customer_input.phone": invoice.customer.phone,
    document_type: invoice.documentType, currency: invoice.currency, issued_on: invoice.issuedOn, due_on: invoice.dueOn, items: invoice.items,
    terms: invoice.terms, instructions: invoice.instructions, notes: invoice.notes,
    payment_type: invoice.fiscalInput?.payment_type ?? null, income_type: invoice.fiscalInput?.income_type ?? null, tax_inclusion: invoice.fiscalInput?.tax_inclusion ?? null,
  };
  for (const item of invoice.items) for (const [key, value] of Object.entries({ description: item.description, quantity: item.quantity, price: item.price, discount: item.discount ?? "", tax: item.tax, classification: item.classification ?? null, tax_treatment: item.taxTreatment ?? null, unit: item.unit ?? null })) fields[`items.${item.id}.${key}`] = value;
  return fields;
}

const amountsKey = (invoice: InvoicePreview) => JSON.stringify([invoice.fiscalInput?.tax_inclusion, invoice.items.map(item => [item.id, item.quantity, item.price, item.tax, item.taxTreatment ?? null, item.discount ?? ""])]);

export type ConnectedInvoiceEditor = {
  busy: boolean; blocked: boolean; fieldErrors: Record<string, string>; savedInput: InvoicePreview | null; status: ReactNode; errorInput?: InvoicePreview | null;
  /** The save that the server refused last. Its fields are in `fieldErrors`. */
  refused: object | null;
  searchCustomers: CustomerSearch; checkPhone: PhoneCheck;
  amounts: DraftAmounts | null; askAmounts: (invoice: InvoicePreview, signal: AbortSignal) => Promise<DraftAmounts>; clock?: Clock;
  askIssuer: (signal: AbortSignal) => Promise<InvoiceIssuer>;
  /** Grows each time the server's saved copy replaces what the editor holds. */
  adopted: number;
  /** Step 4 shows exactly while the review is not `idle`: the screen around the editor owns it. */
  review: ReviewView; canManage: boolean;
  onReview: (invoice: InvoicePreview, options: { newCustomer: boolean }) => void; onLeaveReview: () => void; onPress: () => void; onIssue: (byPointer: boolean) => void; onCheck: () => void; onBusiness: () => void;
};

/** `proceed` is the way out that waits for the save. */
export type SaveOptions = { newCustomer: boolean; proceed?: () => void };

export default function InvoiceEditor({ initial, business, customers, onAddCustomer, onSave, onClose, connection }: { connection?: ConnectedInvoiceEditor; initial: InvoicePreview; business: string; customers: BusinessCustomer[]; onAddCustomer: (customer: BusinessCustomer) => void; onSave: (invoice: InvoicePreview, options?: SaveOptions) => void; onClose: () => void }) {
  const { word, t, locale } = useInvoiceWords();
  const { isBelowDesktop } = useResponsiveLayout();
  const [draft, setDraft] = useState(initial);
  const [adopted, setAdopted] = useState(connection?.adopted ?? 0);
  const [activeItemId, setActiveItemId] = useState(initial.items[0]?.id ?? "");
  const [checkedItems, setCheckedItems] = useState<ReadonlySet<string>>(() => new Set());
  const [itemFocus, setItemFocus] = useState<{ id: string; invalid: boolean } | null>(null);
  const page = useRef<HTMLDivElement>(null), formId = useId();
  const [addingCustomer, setAddingCustomer] = useState(false);
  const [reviewView, setReviewView] = useState<"invoice" | "email">("invoice");
  const [wide, setWide] = useState(true);
  // The step was opened from Revisar, so both ways out of it go back there.
  const [returning, setReturning] = useState(false);
  const [ownStep, setStep] = useState<EditorStep>(() => firstStepWith(connection?.fieldErrors ?? {}) ?? "customer");
  // The save in flight is on the way to Revisar.
  const [toReview, setToReview] = useState(false);
  const [refused, setRefused] = useState(connection?.refused ?? null);
  const review = connection && connection.review.kind !== "idle" ? connection.review : null, step: EditorStep = review ? "review" : ownStep;
  const sending = review?.kind === "issuing" || review?.kind === "lost";
  if (connection && connection.adopted !== adopted) { setAdopted(connection.adopted); setDraft(initial); setAddingCustomer(false); }
  const live = useLiveAmounts({ key: amountsKey(draft), saved: connection?.savedInput && connection.amounts ? { key: amountsKey(connection.savedInput), amounts: connection.amounts } : null, paused: !connection || step === "review", ask: signal => connection!.askAmounts(draft, signal), clock: connection?.clock });
  const [attempted, setAttempted] = useState<ReadonlySet<EditorStep>>(() => new Set());
  const [validationAttempt, setValidationAttempt] = useState(0);
  if (connection && connection.refused !== refused) {
    const target = connection.refused ? firstStepWith(connection.fieldErrors) : null;
    setRefused(connection.refused);
    if (target) { setStep(target); setReturning(returning || toReview); setValidationAttempt(value => value + 1); }
  }
  const stepHeading = useRef<HTMLHeadingElement>(null);
  const values: Record<string, string> = { ...draft.customer, issuedOn: draft.issuedOn, dueOn: draft.dueOn, items: String(draft.items.length) };
  for (const item of draft.items) for (const key of ["description", "quantity", "price", "tax", "discount"] as const) values[`${item.id}-${key}`] = item[key] ?? "";
  const errors = connection ? {} : invoiceDraftErrors(draft);
  const rules: FieldRules<string> = Object.fromEntries(Object.keys(values).map(key => [key, () => errors[key] ? invoicingErrorText(t, errors[key]) : null]));
  const checks = useFieldChecks(rules, values);
  const currentFields = fieldSnapshot(draft), reportedFields = fieldSnapshot(connection?.errorInput ?? connection?.savedInput ?? initial);
  const reportedErrors = Object.fromEntries(Object.entries(connection?.fieldErrors ?? {}).filter(([field]) => JSON.stringify(currentFields[field]) === JSON.stringify(reportedFields[field])));
  const serverError = (key: string) => {
    if (!connection) return null;
    const field = key === "id" ? "customer_id" : key === "issuedOn" ? "issued_on" : key === "dueOn" ? "due_on" : CUSTOMER_FIELDS.some(name => name === key) ? `customer_input.${key === "taxId" ? "tax_id" : key}` : draft.items.reduce((path, item) => key.startsWith(`${item.id}-`) ? `items.${item.id}.${key.slice(item.id.length + 1)}` : path, key);
    const reason = reportedErrors[field];
    return reason ? fieldReason(t, field, reason, locale) : null;
  };
  const errorOf = (key: string) => serverError(key) || checks.errorOf(key) || ((attempted.has(stepForField(key)) || draft.items.some(item => checkedItems.has(item.id) && key.startsWith(`${item.id}-`))) && errors[key] ? invoicingErrorText(t, errors[key]) : null);
  const feedback = (key: string) => ({ id: `invoice-${key}`, error: errorOf(key), onBlur: () => checks.blur(key), reserveMessages: [word(`error_${errors[key] ?? (key === "name" || key.endsWith("description") ? "required" : "date")}`)] });
  const goTo = (next: EditorStep, fromReview = false) => { if (review) connection?.onLeaveReview(); setReturning(fromReview); setStep(next); };
  // Each step starts at its top. What the person has to answer first takes the focus, and on a phone nothing opens the keyboard before a tap.
  const enter = useEffectEvent(() => {
    const heading = stepHeading.current, scroller = heading?.closest(".overflow-y-auto"), first = draft.items[0];
    if (scroller) scroller.scrollTop = 0;
    const refused = page.current?.querySelector<HTMLElement>('[aria-invalid="true"]');
    if (refused) { refused.focus(); return; }
    const start = step === "customer" && !draft.customer.id && !isBelowDesktop ? "invoice-customer-search" : step === "items" && first && !first.description.trim() ? `invoice-${first.id}-description` : null;
    ((start ? document.getElementById(start) : null) ?? heading)?.focus({ preventScroll: true });
  });
  useEffect(() => enter(), [step]);
  useEffect(() => { if (validationAttempt) (page.current?.querySelector<HTMLElement>('[aria-invalid="true"]') ?? stepHeading.current)?.focus(); }, [validationAttempt]);
  useEffect(() => {
    if (!itemFocus || step !== "items") return;
    const item = document.getElementById(`invoice-item-${itemFocus.id}`);
    const control = itemFocus.invalid ? item?.querySelector<HTMLElement>('[aria-invalid="true"]') : document.getElementById(`invoice-${itemFocus.id}-description`);
    control?.focus();
  }, [itemFocus, step]);
  const showErrors = (target: FieldStep) => {
    if (target === "items") {
      const invalid = draft.items.find(item => Object.keys(errors).some(key => key.startsWith(`${item.id}-`)));
      if (invalid) { setActiveItemId(invalid.id); setItemFocus({ id: invalid.id, invalid: true }); }
    }
    goTo(target, returning); setAttempted(current => new Set(current).add(target)); setValidationAttempt(current => current + 1); };
  const wrongIn = (errors: Record<string, string>, target: FieldStep) => Object.keys(errors).some(key => stepForField(key) === target);
  const saveNewCustomer = ({ customer }: InvoicePreview, errors: Record<string, string>) => {
    if (connection || !addingCustomer || wrongIn(errors, "customer")) return;
    onAddCustomer({ ...customer, status: "active" });
    setAddingCustomer(false);
  };
  const next = (invoice = draft) => {
    if (step === "review") return;
    if (connection) { if (step === "terms" || returning) { setToReview(true); connection.onReview(invoice, { newCustomer: addingCustomer }); } else goTo(EDITOR_STEPS[EDITOR_STEPS.indexOf(step) + 1]); return; }
    const errors = invoiceDraftErrors(invoice);
    if ((step === "terms" || returning) && wrongIn(errors, "customer")) { showErrors("customer"); return; }
    if (wrongIn(errors, step)) { showErrors(step); return; }
    if (step === "customer") saveNewCustomer(invoice, errors);
    goTo(returning ? "review" : EDITOR_STEPS[EDITOR_STEPS.indexOf(step) + 1]);
  };
  // From Revisar both ways out of a step check it.
  const back = () => returning ? page.current?.querySelector("form")?.requestSubmit() : goTo(EDITOR_STEPS[EDITOR_STEPS.indexOf(step) - 1]);
  const email = invoiceEmailDraft(draft);
  const emailErrors = invoiceEmailErrors(email);
  const emailChecks = useFieldChecks<keyof typeof email>({
    to: () => emailErrors.to ? word("error_email") : null,
    cc: () => emailErrors.cc ? word("error_email_cc") : null,
    message: () => emailErrors.message ? word("error_email_message") : null,
  }, email);
  const updateEmail = (key: keyof typeof email, value: string) => setDraft(current => ({ ...current, emailDraft: { ...invoiceEmailDraft(current), [key]: value } }));
  const prepareEmail = () => {
    setReviewView("email");
    if (!emailChecks.submit()) { requestAnimationFrame(() => page.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus()); return; }
    if (validDraft(draft)) onSave({ ...draft, emailDraft: email });
  };
  const field = (key: "issuedOn" | "dueOn" | "terms" | "notes" | "instructions", value: string) => setDraft(current => ({ ...current, [key]: value }));
  const updateItem = (id: string, key: keyof InvoiceItem, value: string) => setDraft(current => ({ ...current, items: current.items.map(item => item.id === id ? { ...item, [key]: value } : item) }));
  const addItem = () => {
    if (draft.items.length >= limits.invoice.lines) return;
    if (Object.keys(errors).some(key => key.startsWith(`${activeItemId}-`))) {
      setCheckedItems(current => new Set(current).add(activeItemId));
      setItemFocus({ id: activeItemId, invalid: true });
      return;
    }
    const id = crypto.randomUUID();
    setDraft(current => ({ ...current, items: [...current.items, { id, description: "", quantity: "1", price: "", tax: "0" }] }));
    setActiveItemId(id);
    setItemFocus({ id, invalid: false });
  };
  const removeItem = (id: string) => {
    if (draft.items.length === 1) return;
    const index = draft.items.findIndex(item => item.id === id);
    const remaining = draft.items.filter(item => item.id !== id);
    setDraft(current => ({ ...current, items: current.items.filter(item => item.id !== id) }));
    if (activeItemId === id) {
      const next = remaining[Math.min(index, remaining.length - 1)];
      setActiveItemId(next.id);
      setItemFocus({ id: next.id, invalid: false });
    }
  };
  const numberField = (item: InvoiceItem, index: number, key: "quantity" | "price" | "tax" | "discount") => {
    const value = item[key] ?? "";
    const fieldKey = `${item.id}-${key}`;
    const money = key === "price" || key === "discount";
    return <FormField {...feedback(fieldKey)} reserveMessages={[]} label={word(key === "discount" ? "item_discount" : key, { currency: draft.currency })} required={key !== "discount"} inputMode="decimal" autoComplete="off" maxLength={connection ? 32 : key === "quantity" ? 7 : key === "tax" ? 6 : 10} value={value} placeholder={word(money ? "placeholder_discount" : key === "quantity" ? "placeholder_quantity" : "placeholder_tax")} aria-label={`${word(key === "discount" ? "item_discount" : key, { currency: draft.currency })} ${index + 1}`} onChange={event => updateItem(item.id, key, event.target.value)} onPaste={event => {
      event.preventDefault();
      const input = event.currentTarget;
      updateItem(item.id, key, value.slice(0, input.selectionStart ?? 0) + event.clipboardData.getData("text") + value.slice(input.selectionEnd ?? value.length));
    }} onBlur={() => {
      checks.blur(fieldKey);
      if (connection) return;
      const parsed = hundredths(value);
      if (value && parsed !== null && !errors[fieldKey]) updateItem(item.id, key, money ? `${Math.floor(parsed / 100)}.${String(parsed % 100).padStart(2, "0")}` : value.trim().replace(",", "."));
    }} />;
  };
  const save = (proceed?: () => void) => {
    saveNewCustomer(draft, errors); setToReview(false);
    onSave(draft, { newCustomer: Boolean(connection) && addingCustomer, proceed });
  };
  const changed = JSON.stringify(draft) !== JSON.stringify(initial);
  const { setDirty, leave, question } = useLeaveQuestion(onClose, { title: word("unsaved"), description: word("leave_note"), label: word("save_draft"), onSave: save });
  useLayoutEffect(() => setDirty(changed), [setDirty, changed]);
  // A request in flight answers into the panel that sent it, so the panel stays until it does.
  const close = () => { if (!connection?.busy && review?.kind !== "issuing" && leave()) onClose(); };
  const tabbed = step === "review" && !connection;
  const links = <nav className={styles.reviewEditLinks} aria-label={word("edit")}>{EDITOR_STEPS.filter(candidate => candidate !== "review").map(candidate => <button type="button" className={quietButtonClass} key={candidate} onClick={() => goTo(candidate, true)}>{word(`editor_step_${candidate}`)}</button>)}</nav>;
  const locked = Boolean(connection?.busy || connection?.blocked);
  const copy = review && "copy" in review ? review.copy : null;
  const beside = wide && !isBelowDesktop;
  // The copy of the server has the Business, so nothing asks for it while a copy is here or on its way.
  const issuer = useInvoiceIssuer(beside && !copy && review?.kind !== "checking", connection?.askIssuer);
  const sheet = !connection ? null : copy ? paperFromCopy(copy, draft, "draft") : paperFromDraft(draft, { business, seller: issuer, amounts: live });
  // Nobody knows yet whether a lost send went out, so nothing offers a change. While a request runs the pencils stay and do nothing.
  const pencils = review && review.kind !== "lost" ? (part: FieldStep) => { if (!locked && !sending) goTo(part, true); } : undefined;
  const paper = sheet ? <InvoicePaper paper={sheet} active={step} onEdit={pencils} /> : <InvoiceDocument invoice={draft} business={business} activeSection={beside ? step : undefined} />;
  const total = sheet ? sheet.total : invoiceAmounts(draft)?.total ?? null;
  const taxed = draft.items.some(item => item.taxTreatment ? item.taxTreatment === "taxable" : Number(item.tax) > 0);
  const totalBlock = <p className={`mr-auto ${frame.total}`}><small>{taxed ? word("total_with_tax") : t("business.terms.total")}</small><strong>{total === null ? "-" : <InvoiceMoney amount={total} currency={draft.currency} />}</strong></p>;
  const nextButton = <PanelButton type="submit" form={formId} blocked={locked} className={step === "customer" ? undefined : BESIDE_TOTAL}>{word("next")}</PanelButton>;
  const withTotal = review !== null && ("copy" in review && review.kind !== "lost" || review.kind === "checking");
  const primary = review && hasPrimary(review, connection!.canManage) ? <ReviewPrimary view={review} canManage={connection!.canManage} className={!isBelowDesktop ? "min-h-12 w-full" : withTotal ? BESIDE_TOTAL : ""} onBusiness={connection!.onBusiness} onPress={connection!.onPress} onIssue={connection!.onIssue} onCheck={connection!.onCheck} /> : null;
  const backButton = step === "customer" && !returning || review?.kind === "lost" ? null : <PanelButton tone="secondary" blocked={locked || sending} onClick={back}>{t("common.back")}</PanelButton>;
  const foot = isBelowDesktop
    ? step === "review" ? primary && { buttons: <>{withTotal ? totalBlock : null}{primary}</> } : { buttons: <>{step === "customer" ? null : totalBlock}{nextButton}</> }
    : step === "review" ? backButton && { buttons: backButton } : { keep: <PanelButton tone="secondary" className="mr-auto" busy={connection?.busy} blocked={connection?.blocked} onClick={() => save()}>{word("save_draft")}</PanelButton>, buttons: <>{backButton}{nextButton}</> };
  return <>
  <InvoiceEditorFrame step={step} source={connection ? "connected" : "preview"} busy={connection?.busy} wide={wide} onWide={setWide} onBack={isBelowDesktop && backButton && !locked && !sending ? back : null} onClose={close} foot={foot}
    paper={<>{tabbed ? <div className={styles.stageTabs} role="tablist" aria-label={word("review_preview")}>
        {(["invoice", "email"] as const).map(tab => <button key={tab} type="button" role="tab" id={`review-tab-${tab}`} aria-selected={reviewView === tab} aria-controls="invoice-review-preview" tabIndex={reviewView === tab ? 0 : -1} onClick={() => setReviewView(tab)} onKeyDown={event => {
          if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
          event.preventDefault();
          const next = event.key === "Home" ? "invoice" : event.key === "End" ? "email" : tab === "invoice" ? "email" : "invoice";
          setReviewView(next);
          document.getElementById(`review-tab-${next}`)?.focus();
        }}>{word(tab === "invoice" ? "invoice" : "email_preview")}</button>)}
      </div> : null}<div id="invoice-review-preview" role={tabbed ? "tabpanel" : undefined} aria-labelledby={tabbed ? `review-tab-${reviewView}` : undefined}>{tabbed && reviewView === "email" ? <InvoiceEmailPreview invoice={draft} business={business} /> : paper}</div></>}>
    <div ref={page} className={styles.formCard}>
      {connection?.status}
      <div key={step} className={frame.step}>
        <div>
          <h3 ref={stepHeading} tabIndex={-1} className={frame.heading}>{review?.kind === "issuer" ? t("workspace_setup_preview.invoice_needs_title") : word(step === "customer" ? "editor_customer_heading" : step === "review" && (!review || "notice" in review) ? "editor_review_heading" : `editor_step_${step}`)}</h3>
          {step === "items" && (!connection || invoicePieceShown("currency")) ? <ToolbarPicker label={word("currency")} value={draft.currency}>{close => CURRENCIES.map(currency => <button key={currency} type="button" className={styles.option} onClick={() => { setDraft(current => ({ ...current, currency })); close(); }}>{currency}</button>)}</ToolbarPicker> : null}
          {review ? "notice" in review || review.kind === "fields" ? <p className={frame.under}>{t(`business.invoicing.${review.kind === "fields" ? "invalid" : "review_help"}`)}</p> : null : step === "review" ? <p className={frame.under}>{word(`editor_help_${step}`)}</p> : null}
          {review?.kind === "checking" ? <p role="status" className={frame.under}>{t("workspace_setup_preview.checking_short")}</p> : null}
        </div>
        {step === "customer" ? <InvoiceCustomerStep id={formId} customers={customers} search={connection?.searchCustomers} customer={draft.customer} kind={addingCustomer ? "new" : draft.customer.id === ONLY_IN_INVOICE ? "invoice" : "saved"} locked={locked} needsTaxId={needsBuyerTaxId(draft.documentType, reportedErrors["customer_input.tax_id"])} errorOf={errorOf} checkPhone={connection?.checkPhone}
          onField={(key, value) => setDraft(current => ({ ...current, customer: { ...current.customer, [key]: value } }))} onCustomer={(customer, isNew) => { setDraft(current => ({ ...current, customer })); setAddingCustomer(isNew); }} onNext={customer => { const chosen = { ...draft, customer }; setDraft(chosen); next(chosen); }} />
        : <form id={formId} noValidate onSubmit={event => { event.preventDefault(); if (locked) return; if (step !== "review") next(); else if (!connection) prepareEmail(); }}><fieldset className={styles.formCard} disabled={locked}>
        {step === "terms" ? <>
        <div className={fieldLabelClass}><span>{t("business.comprobante_type.title")}</span>
        <ToolbarPicker label={t("business.comprobante_type.title")} value={t(`business.comprobante_type.${draft.documentType}`)}>{close => (["E32", "E31"] as const).map(documentType => <button type="button" key={documentType} className={styles.option} onClick={() => { setDraft(current => ({ ...current, documentType })); close(); }}>{t(`business.comprobante_type.${documentType}`)}</button>)}</ToolbarPicker>
        </div>
        {connection ? <InvoiceTermsFiscalFields value={draft.fiscalInput} errors={reportedErrors} onChange={fiscalInput => setDraft(current => ({ ...current, fiscalInput }))} /> : null}
        <div className={styles.dateFields}>{(["issuedOn", "dueOn"] as const).map(key => <InvoiceDateField due={key === "dueOn"} key={key} id={`invoice-${key}`} label={word(key === "issuedOn" ? "issue_date" : "due_date")} value={draft[key]} error={errorOf(key)} onBlur={() => checks.blur(key)} onChange={value => field(key, value)} />)}</div>
        {(["terms", "instructions"] as const).map(key => <label className={fieldLabelClass} key={key}>{word(key)}<textarea rows={2} className={fieldClass} maxLength={limits.invoice[key]} value={draft[key]} placeholder={word(`placeholder_${key}`)} onChange={event => field(key, event.target.value)} /><span className={styles.counter}>{draft[key].length}/{limits.invoice[key]}</span>{serverError(key) ? <span role="alert" className={styles.error}>{serverError(key)}</span> : null}</label>)}
        </> : null}
        {step === "items" ? <>
        <div className={styles.itemList}>
          {draft.items.map((item, index) => {
            const expanded = activeItemId === item.id;
            const amount = connection ? live?.line_amounts.find(line => line.id === item.id)?.total : invoiceLineAmounts(item)?.total;
            return <fieldset id={`invoice-item-${item.id}`} className={styles.item} key={item.id} data-expanded={expanded}>
              <legend className="sr-only">{word("item_number", { count: index + 1 })}</legend>
              {expanded ? <><div id={`invoice-item-fields-${item.id}`} className={styles.itemFields}>
                <FormField {...feedback(`${item.id}-description`)} reserveMessages={[]} label={word("description")} required maxLength={limits.line.description} value={item.description} placeholder={word("item_placeholder")} onChange={event => updateItem(item.id, "description", event.target.value)} />
                {numberField(item, index, "quantity")}
                {numberField(item, index, "price")}
              </div>{connection ? <InvoiceItemFiscalFields item={item} errors={reportedErrors} onChange={patch => setDraft(current => ({ ...current, items: current.items.map(value => value.id === item.id ? { ...value, ...patch } : value) }))} /> : null}</> : <button type="button" className={styles.itemSummary} aria-expanded={false} aria-label={word("edit_item", { count: index + 1, name: item.description || word("item_number", { count: index + 1 }) })} onClick={() => { setActiveItemId(item.id); setItemFocus({ id: item.id, invalid: false }); }}>
                <span><strong>{item.description || word("item_number", { count: index + 1 })}</strong><small>{item.quantity} × {hundredths(item.price) !== null ? <InvoiceMoney amount={hundredths(item.price)!} currency={draft.currency} /> : "-"}</small></span>
                <span className={styles.itemSummaryAmount}>{amount === undefined ? "-" : <InvoiceMoney amount={amount} currency={draft.currency} />}<ChevronDown size={16} aria-hidden="true" /></span>
              </button>}
              <button type="button" className={`${styles.iconButton} ${styles.itemRemove}`} disabled={draft.items.length === 1} aria-label={word("remove_item", { count: index + 1 })} onClick={() => removeItem(item.id)}><Trash2 size={17} /></button>
              {expanded ? <div className={styles.itemAdjustment}>
                {numberField(item, index, "tax")}
                {numberField(item, index, "discount")}
                <div className={styles.itemTotal}><span>{word("item_total")}</span><strong>{amount === undefined ? "-" : <InvoiceMoney amount={amount} currency={draft.currency} />}</strong></div>
              </div> : null}
            </fieldset>;
          })}
        </div>
        <button type="button" className={`${quietButtonClass} ${styles.addItem}`} disabled={draft.items.length >= limits.invoice.lines} onClick={addItem}><Plus size={17} />{word("add_item")}</button>
        {connection ? null : <p className={styles.muted}>{word("tax_note")}</p>}
        <label className={fieldLabelClass}>{word("notes")}<textarea rows={2} className={fieldClass} maxLength={limits.invoice.notes} value={draft.notes} placeholder={word("placeholder_notes")} onChange={event => field("notes", event.target.value)} /><span className={styles.counter}>{draft.notes.length}/{limits.invoice.notes}</span></label>
        </> : null}
        {step === "review" ? <>
        {isBelowDesktop ? null : primary}
        {review ? <InvoiceReviewStep view={review} invoice={draft} document={beside ? null : paper} canManage={connection!.canManage} onStep={target => goTo(target, true)} onRetry={() => connection!.onReview(draft, { newCustomer: addingCustomer })} /> : links}
        {!connection || invoicePieceShown("email") ? <>
        <FormField id="invoice-email-to" label={word("email_to")} value={email.to} type="email" autoComplete="off" maxLength={emailAddress.max_length} placeholder={word("placeholder_email")} error={emailChecks.errorOf("to")} onBlur={() => emailChecks.blur("to")} reserveMessages={[word("error_email")]} onChange={event => updateEmail("to", event.target.value)} />
        <FormField id="invoice-email-cc" label={word("email_cc")} value={email.cc} autoComplete="off" maxLength={CC_LINE_LENGTH} placeholder={word("email_cc_placeholder")} error={emailChecks.errorOf("cc")} onBlur={() => emailChecks.blur("cc")} reserveMessages={[word("error_email_cc")]} onChange={event => updateEmail("cc", event.target.value)} />
        <label className={fieldLabelClass} htmlFor="invoice-email-message">{word("email_message")}<textarea id="invoice-email-message" rows={3} className={fieldClass} maxLength={limits.invoice.message} value={email.message} placeholder={word("email_message_placeholder")} onChange={event => updateEmail("message", event.target.value)} /><span className={styles.counter}>{email.message.length}/{limits.invoice.message}</span></label>
        </> : null}
        {connection ? null : <div className={styles.reviewSubmit}>
          <button className={`${primaryButtonClass} min-h-12`} type="submit">{word("email_save_preparation")}</button>
          <p className={styles.muted}>{word("email_local_boundary")}</p>
        </div>}
        </> : null}
        {attempted.has(step) && Object.keys(errors).some(key => stepForField(key) === step) ? <p role="alert" className={styles.error}>{word("editor_check_step")}</p> : null}
        </fieldset></form>}
      </div>
    </div>
  </InvoiceEditorFrame>
    {question}
  </>;
}
