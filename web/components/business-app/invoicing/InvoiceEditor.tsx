"use client";

import { useEffect, useEffectEvent, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import emailAddress from "@cuadrao/shared/email-address.json";
import limits from "@cuadrao/shared/invoice-text-limits.json";
import { FormField, useFieldChecks } from "@/components/ui/FormField";
import InvoiceDateField from "./InvoiceDateField";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import { fieldClass, fieldLabelClass } from "@/components/ui/form-field";
import { primaryButtonClass, quietButtonClass } from "../business-ui";
import { ToolbarPicker } from "../transacciones/RecordsToolbar";
import { useLeaveQuestion } from "../useLeaveQuestion";
import InvoiceDocument, { InvoiceMoney, useInvoiceWords } from "./InvoiceDocument";
import InvoiceEmailPreview from "./InvoiceEmailPreview";
import { CC_LINE_LENGTH, CURRENCIES, ONLY_IN_INVOICE, invoiceAmounts, invoiceLineAmounts, invoiceEmailDraft, invoiceEmailErrors, invoiceDraftErrors, invoiceKey, lineField, linePath, validDraft, type InvoicePreview, type LineKind } from "./invoice-preview-model";
import type { DraftAmounts, InvoiceIssuer } from "@/lib/business-invoices-api";
import InvoiceEditorFrame from "./InvoiceEditorFrame";
import { InvoiceTermsFiscalFields } from "./InvoiceFiscalFields";
import InvoiceLinesStep from "./InvoiceLinesStep";
import InvoiceNote from "./InvoiceNote";
import InvoiceReviewStep, { ReviewPrimary, hasPrimary } from "./InvoiceReviewStep";
import { PanelButton } from "./PanelFooter";
import InvoicePaper from "./InvoicePaper";
import { paperFromCopy, paperFromDraft } from "./invoice-paper";
import { invoicePieceShown } from "./invoice-hidden-pieces";
import { EDITOR_STEPS, fieldReason, firstWrong, needsBuyerTaxId, type EditorStep, type FieldStep } from "./invoice-words";
import { controlId, focusField, focusInvalid } from "./focus-field";
import { stillRefused } from "./refused-fields";
import type { Clock } from "./use-invoice-reads";
import type { ReviewView } from "./use-invoice-review";
import { useInvoiceIssuer } from "./use-invoice-issuer";
import { useLiveAmounts } from "./use-live-amounts";
import InvoiceCustomerStep from "./InvoiceCustomerStep";
import type { PhoneCheck } from "./CustomerFields";
import type { BusinessCustomer } from "./customer-preview-model";
import type { CustomerSearch } from "./use-customer-search";
import { customerErrors, customerPath } from "./customer-validation";
import frame from "./invoice-editor.module.css";
import styles from "./invoicing-preview.module.css";

/** On a phone the button gives way before the total does. */
const BESIDE_TOTAL = "max-tablet:min-w-min max-tablet:flex-[0_1_152px]!";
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
  /** The person answered «¿Es un producto o un servicio?» for a line. */
  onKind: (kind: LineKind) => void;
  onReview: (invoice: InvoicePreview, options: { newCustomer: boolean }) => void; onLeaveReview: () => void; onPress: () => void; onIssue: (byPointer: boolean) => void; onCheck: () => void; onBusiness: () => void;
};

/** `proceed` is the way out that waits for the save. */
export type SaveOptions = { newCustomer: boolean; proceed?: () => void };

export default function InvoiceEditor({ initial, business, customers, onAddCustomer, onSave, onClose, connection }: { connection?: ConnectedInvoiceEditor; initial: InvoicePreview; business: string; customers: BusinessCustomer[]; onAddCustomer: (customer: BusinessCustomer) => void; onSave: (invoice: InvoicePreview, options?: SaveOptions) => void; onClose: () => void }) {
  const { word, t, locale } = useInvoiceWords();
  const { isBelowDesktop } = useResponsiveLayout();
  const [draft, setDraft] = useState(initial);
  const [adopted, setAdopted] = useState(connection?.adopted ?? 0);
  const page = useRef<HTMLDivElement>(null), formId = useId();
  const [addingCustomer, setAddingCustomer] = useState(false);
  const [reviewView, setReviewView] = useState<"invoice" | "email">("invoice");
  const [wide, setWide] = useState(true);
  // The step was opened from Revisar, so both ways out of it go back there.
  const [returning, setReturning] = useState(false);
  const [wrong] = useState(() => firstWrong(connection?.fieldErrors ?? {}));
  const [ownStep, setStep] = useState<EditorStep>(wrong?.step ?? "customer");
  // Each arrival starts its step again, also when a refusal brings the person back to the same one. `field` is what they come for.
  const [arrival, setArrival] = useState<{ count: number; field: string | null }>({ count: 0, field: wrong?.field ?? null });
  const [chosenLine, setChosenLine] = useState(() => wrong && lineField(wrong.field)?.[0] || null);
  // What the check of the example found, and the invoice that it read.
  const [own, setOwn] = useState<{ errors: Record<string, string>; input: InvoicePreview } | null>(null);
  // The save in flight is on the way to Revisar.
  const [toReview, setToReview] = useState(false);
  const [refused, setRefused] = useState(connection?.refused ?? null);
  const review = connection && connection.review.kind !== "idle" ? connection.review : null, step: EditorStep = review ? "review" : ownStep;
  const sending = review?.kind === "issuing" || review?.kind === "lost";
  if (connection && connection.adopted !== adopted) { setAdopted(connection.adopted); setDraft(initial); setAddingCustomer(false); }
  const live = useLiveAmounts({ key: amountsKey(draft), saved: connection?.savedInput && connection.amounts ? { key: amountsKey(connection.savedInput), amounts: connection.amounts } : null, paused: !connection || step === "review", ask: signal => connection!.askAmounts(draft, signal), clock: connection?.clock });
  const locked = Boolean(connection?.busy || connection?.blocked);
  // What the person sees during a save is what was sent.
  const edit = (change: (current: InvoicePreview) => InvoicePreview) => { if (!locked) setDraft(change); };
  const open = (next: EditorStep, fromReview: boolean, field: string | null) => {
    const line = field ? lineField(field) : null;
    if (line) setChosenLine(line[0]);
    setReturning(fromReview); setStep(next); setArrival(({ count }) => ({ count: count + 1, field }));
  };
  if (connection && connection.refused !== refused) {
    const wrong = connection.refused ? firstWrong(connection.fieldErrors) : null;
    setRefused(connection.refused);
    if (wrong) open(wrong.step, returning || toReview, wrong.field);
  }
  const goTo = (next: EditorStep, fromReview = false, field: string | null = null) => { if (review) connection?.onLeaveReview(); open(next, fromReview, field); };
  const line = draft.items.find(item => item.id === chosenLine) ?? draft.items[0];
  const stepHeading = useRef<HTMLHeadingElement>(null);
  const refusal = connection ? { errors: connection.fieldErrors, input: connection.errorInput ?? connection.savedInput ?? initial } : own;
  const standing = refusal ? stillRefused(refusal.errors, refusal.input, draft) : {};
  const reported = (field: string) => standing[field] ? fieldReason(t, field, standing[field], locale) : null;
  // Each step starts at its top. What the person has to answer first takes the focus, and on a phone nothing opens the keyboard before a tap.
  const enter = useEffectEvent(() => {
    const heading = stepHeading.current, scroller = heading?.closest(".overflow-y-auto");
    if (scroller) scroller.scrollTop = 0;
    if (step !== "review" && (focusField(arrival.field ? document.getElementById(controlId(arrival.field)) : null) || focusInvalid(page.current))) return;
    const start = step === "customer" && !draft.customer.id && !isBelowDesktop ? "invoice-customer-search" : step === "items" && line && !line.description.trim() ? controlId(linePath(line.id, "description")) : null;
    ((start ? document.getElementById(start) : null) ?? heading)?.focus({ preventScroll: true });
  });
  useEffect(() => enter(), [step, arrival]);
  const saveNewCustomer = ({ customer }: InvoicePreview) => {
    if (connection || !addingCustomer || Object.keys(customerErrors(customer)).length) return;
    onAddCustomer({ ...customer, status: "active" });
    setAddingCustomer(false);
  };
  const next = (invoice = draft) => {
    if (step === "review") return;
    if (step === "customer") saveNewCustomer(invoice);
    if (step !== "terms" && !returning) { goTo(EDITOR_STEPS[EDITOR_STEPS.indexOf(step) + 1]); return; }
    if (connection) { setToReview(true); connection.onReview(invoice, { newCustomer: addingCustomer }); return; }
    const errors = invoiceDraftErrors(invoice), wrong = firstWrong(errors);
    setOwn({ errors, input: invoice });
    if (wrong) goTo(wrong.step, returning, wrong.field); else goTo("review");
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
  const field = (key: "issuedOn" | "dueOn" | "terms" | "notes" | "instructions", value: string) => edit(current => ({ ...current, [key]: value }));
  const save = (proceed?: () => void) => {
    saveNewCustomer(draft); setToReview(false);
    onSave(draft, { newCustomer: Boolean(connection) && addingCustomer, proceed });
  };
  const changed = invoiceKey(draft) !== invoiceKey(initial);
  const { setDirty, leave, question } = useLeaveQuestion(onClose, { title: word("unsaved"), description: word("leave_note"), label: word("save_draft"), onSave: save });
  useLayoutEffect(() => setDirty(changed), [setDirty, changed]);
  // A request in flight answers into the panel that sent it, so the panel stays until it does.
  const close = () => { if (!connection?.busy && review?.kind !== "issuing" && leave()) onClose(); };
  const tabbed = step === "review" && !connection;
  const links = <nav className={styles.reviewEditLinks} aria-label={word("edit")}>{EDITOR_STEPS.filter(candidate => candidate !== "review").map(candidate => <button type="button" className={quietButtonClass} key={candidate} onClick={() => goTo(candidate, true)}>{word(`editor_step_${candidate}`)}</button>)}</nav>;
  const copy = review && "copy" in review ? review.copy : null;
  const beside = wide && !isBelowDesktop;
  // The copy of the server has the Business, so nothing asks for it while a copy is here or on its way.
  const issuer = useInvoiceIssuer(beside && !copy && review?.kind !== "checking", connection?.askIssuer);
  const sheet = !connection ? null : copy ? paperFromCopy(copy, draft, "draft") : paperFromDraft(draft, { business, seller: issuer, amounts: live });
  // Nobody knows yet whether a lost send went out, so nothing offers a change. While a request runs the pencils stay and do nothing.
  const pencils = review && review.kind !== "lost" ? (part: FieldStep) => { if (!locked && !sending) goTo(part, true); } : undefined;
  const paper = sheet ? <InvoicePaper paper={sheet} active={step} onEdit={pencils} /> : <InvoiceDocument invoice={draft} business={business} activeSection={beside ? step : undefined} />;
  const netOf = (item: InvoicePreview["items"][number]) => {
    if (connection) return live?.line_amounts.find(({ id }) => id === item.id)?.net ?? null;
    const amounts = invoiceLineAmounts(item);
    return amounts && amounts.subtotal - amounts.discount;
  };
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
      <div key={`${step}-${arrival.count}`} className={frame.step}>
        <div>
          <h3 ref={stepHeading} tabIndex={-1} className={frame.heading}>{review?.kind === "issuer" ? t("workspace_setup_preview.invoice_needs_title") : word(step === "customer" ? "editor_customer_heading" : step === "review" && (!review || "notice" in review) ? "editor_review_heading" : `editor_step_${step}`)}</h3>
          {step === "items" && (!connection || invoicePieceShown("currency") || initial.currency !== "DOP") ? <div id={controlId("currency")}><ToolbarPicker label={word("currency")} value={draft.currency}>{close => CURRENCIES.map(currency => <button key={currency} type="button" className={styles.option} onClick={() => { edit(current => ({ ...current, currency })); close(); }}>{currency}</button>)}</ToolbarPicker>{reported("currency") ? <InvoiceNote tone="error">{reported("currency")}</InvoiceNote> : null}</div> : null}
          {review ? "notice" in review || review.kind === "fields" ? <p className={frame.under}>{t(`business.invoicing.${review.kind === "fields" ? "invalid" : "review_help"}`)}</p> : null : step === "review" ? <p className={frame.under}>{word(`editor_help_${step}`)}</p> : null}
          {review?.kind === "checking" ? <p role="status" className={frame.under}>{t("workspace_setup_preview.checking_short")}</p> : null}
        </div>
        {step === "customer" ? <InvoiceCustomerStep id={formId} customers={customers} search={connection?.searchCustomers} customer={draft.customer} kind={addingCustomer ? "new" : draft.customer.id === ONLY_IN_INVOICE ? "invoice" : "saved"} locked={locked} needsTaxId={needsBuyerTaxId(draft.documentType, standing["customer_input.tax_id"])} errorOf={key => reported(key === "id" ? "customer_id" : customerPath(key))} checkPhone={connection?.checkPhone}
          onField={(key, value) => edit(current => ({ ...current, customer: { ...current.customer, [key]: value } }))} onCustomer={(customer, isNew) => { edit(current => ({ ...current, customer })); setAddingCustomer(isNew); }} onNext={customer => { const chosen = { ...draft, customer }; setDraft(chosen); next(chosen); }} />
        : step === "items" ? <><InvoiceLinesStep id={formId} items={draft.items} currency={draft.currency} open={line?.id ?? ""} locked={locked} included={draft.fiscalInput?.tax_inclusion === "included"} netOf={netOf} reported={reported}
          onOpen={setChosenLine} onItems={change => edit(current => ({ ...current, items: change(current.items) }))} onKind={kind => connection?.onKind(kind)} onNext={next} />{connection ? null : <p className={styles.muted}>{word("tax_note")}</p>}</>
        : <form id={formId} noValidate onSubmit={event => { event.preventDefault(); if (locked) return; if (step !== "review") next(); else if (!connection) prepareEmail(); }}><fieldset className={styles.formCard} disabled={locked}>
        {step === "terms" ? <>
        <div className={fieldLabelClass}><span>{t("business.comprobante_type.title")}</span>
        <ToolbarPicker label={t("business.comprobante_type.title")} value={t(`business.comprobante_type.${draft.documentType}`)}>{close => (["E32", "E31"] as const).map(documentType => <button type="button" key={documentType} className={styles.option} onClick={() => { edit(current => ({ ...current, documentType })); close(); }}>{t(`business.comprobante_type.${documentType}`)}</button>)}</ToolbarPicker>
        </div>
        {connection ? <InvoiceTermsFiscalFields value={draft.fiscalInput} errors={standing} onChange={fiscalInput => edit(current => ({ ...current, fiscalInput }))} /> : null}
        <div className={styles.dateFields}>{(["issuedOn", "dueOn"] as const).map(key => <InvoiceDateField due={key === "dueOn"} key={key} id={`invoice-${key}`} label={word(key === "issuedOn" ? "issue_date" : "due_date")} value={draft[key]} error={reported(key === "issuedOn" ? "issued_on" : "due_on")} onChange={value => field(key, value)} />)}</div>
        {(["terms", "instructions", "notes"] as const).map(key => <label className={fieldLabelClass} key={key}>{word(key)}<textarea rows={2} className={fieldClass} maxLength={limits.invoice[key]} value={draft[key]} placeholder={word(`placeholder_${key}`)} onChange={event => field(key, event.target.value)} /><span className={styles.counter}>{draft[key].length}/{limits.invoice[key]}</span>{reported(key) ? <span role="alert" className={styles.error}>{reported(key)}</span> : null}</label>)}
        </> : null}
        {step === "review" ? <>
        {isBelowDesktop ? null : primary}
        {review ? <InvoiceReviewStep view={review} invoice={draft} document={beside ? null : paper} canManage={connection!.canManage} onStep={(target, field) => goTo(target, true, field)} onRetry={() => connection!.onReview(draft, { newCustomer: addingCustomer })} /> : links}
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
        </fieldset></form>}
      </div>
    </div>
  </InvoiceEditorFrame>
    {question}
  </>;
}
