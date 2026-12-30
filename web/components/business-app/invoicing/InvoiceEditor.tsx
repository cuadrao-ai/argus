"use client";

import { useEffect, useEffectEvent, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import emailAddress from "@cuadrao/shared/email-address.json";
import limits from "@cuadrao/shared/invoice-text-limits.json";
import { FormField, useFieldChecks } from "@/components/ui/FormField";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import { fieldClass, fieldLabelClass } from "@/components/ui/form-field";
import { primaryButtonClass, quietButtonClass } from "../business-ui";
import { ToolbarPicker } from "../transacciones/RecordsToolbar";
import { useLeaveQuestion } from "../useLeaveQuestion";
import InvoiceDocument, { InvoiceAmount, useInvoiceWords } from "./InvoiceDocument";
import InvoiceEmailPreview from "./InvoiceEmailPreview";
import { CC_LINE_LENGTH, CURRENCIES, ONLY_IN_INVOICE, invoiceAmounts, invoiceLineAmounts, invoiceEmailDraft, invoiceEmailErrors, invoiceDraftErrors, invoiceKey, lineField, linePath, validDraft, type InvoicePreview, type LineKind } from "./invoice-preview-model";
import type { DraftAmounts, InvoiceIssuer } from "@/lib/business-invoices-api";
import InvoiceEditorFrame from "./InvoiceEditorFrame";
import InvoiceLinesStep from "./InvoiceLinesStep";
import InvoiceNote from "./InvoiceNote";
import InvoiceReviewStep, { ReviewPrimary, hasNews } from "./InvoiceReviewStep";
import InvoiceTermsStep from "./InvoiceTermsStep";
import { PanelButton } from "./PanelFooter";
import InvoicePaper from "./InvoicePaper";
import { paperFromCopy, paperFromDraft } from "./invoice-paper";
import { invoicePieceShown } from "./invoice-hidden-pieces";
import { EDITOR_STEPS, fieldReason, firstWrong, needsBuyerTaxId, type EditorStep, type FieldStep } from "./invoice-words";
import { controlId, focusField, focusInvalid } from "./focus-field";
import { stillRefused } from "./refused-fields";
import type { Clock } from "./use-invoice-reads";
import type { ReviewView } from "./use-invoice-review";
import { useSampleReview } from "./use-sample-review";
import { useInvoiceIssuer } from "./use-invoice-issuer";
import { useLiveAmounts } from "./use-live-amounts";
import InvoiceCustomerStep, { NOBODY, showsForm } from "./InvoiceCustomerStep";
import type { CustomerField, PhoneCheck } from "./CustomerFields";
import type { BusinessCustomer } from "./customer-preview-model";
import type { CustomerSearch } from "./use-customer-search";
import { customerErrors, customerPath } from "./customer-validation";
import frame from "./invoice-editor.module.css";
import styles from "./invoicing-preview.module.css";

/** On a phone the button gives way before the total does. */
const BESIDE_TOTAL = "max-tablet:min-w-min! max-tablet:flex-[0_1_152px]!";
const amountsKey = (invoice: InvoicePreview) => JSON.stringify([invoice.fiscalInput.tax_inclusion, invoice.items.map(item => [item.id, item.quantity, item.price, item.tax, item.taxTreatment ?? null, item.discount ?? ""])]);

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

/** What Revisar needs from the screen around the editor. The example answers it with its sample. */
export type InvoiceReviewer = Pick<ConnectedInvoiceEditor, "review" | "canManage" | "onPress" | "onIssue" | "onCheck" | "onBusiness" | "onReview" | "onLeaveReview">;
/** For the example: `atReview` opens a draft where «Revisar» of its panel leads, and `onIssue` issues it in the sample. */
export type SampleInvoiceEditor = { atReview: boolean; onIssue: (invoice: InvoicePreview) => void };

/** `proceed` is the way out that waits for the save. */
export type SaveOptions = { newCustomer: boolean; proceed?: () => void };

export default function InvoiceEditor({ initial, business, customers, onAddCustomer, onSave, onClose, connection, sample }: { connection?: ConnectedInvoiceEditor; sample?: SampleInvoiceEditor; initial: InvoicePreview; business: string; customers: BusinessCustomer[]; onAddCustomer: (customer: BusinessCustomer) => void; onSave: (invoice: InvoicePreview, options?: SaveOptions) => void; onClose: () => void }) {
  const { word, t, locale } = useInvoiceWords();
  const { isBelowDesktop } = useResponsiveLayout();
  const [draft, setDraft] = useState(initial);
  const [adopted, setAdopted] = useState(connection?.adopted ?? 0);
  const page = useRef<HTMLDivElement>(null), formId = useId();
  const [addingCustomer, setAddingCustomer] = useState(false);
  // Step 1. `customerForm`: «Editar» of the card opened the form, or it opened by itself and stays until «Siguiente».
  const [customerForm, setCustomerForm] = useState<"card" | "itself" | null>(null), [searched, setSearched] = useState("");
  const [reviewView, setReviewView] = useState<"invoice" | "email">("invoice");
  const [wide, setWide] = useState(true);
  // The step was opened from Revisar, so both ways out of it go back there.
  const [returning, setReturning] = useState(false);
  const [wrong] = useState(() => firstWrong(connection?.fieldErrors ?? {}));
  const [ownStep, setStep] = useState<EditorStep>(wrong?.step ?? (sample?.atReview ? "review" : "customer"));
  // Each arrival starts its step again, also when a refusal brings the person back to the same one. `field` is what they come for.
  const [arrival, setArrival] = useState<{ count: number; field: string | null }>({ count: 0, field: wrong?.field ?? null });
  const [chosenLine, setChosenLine] = useState(() => wrong && lineField(wrong.field)?.[0] || null);
  // What the check of the example found, and the invoice that it read.
  const [own, setOwn] = useState<{ errors: Record<string, string>; input: InvoicePreview } | null>(() => sample?.atReview ? { errors: invoiceDraftErrors(initial), input: initial } : null);
  // The save in flight is on the way to Revisar.
  const [toReview, setToReview] = useState(false);
  const [refused, setRefused] = useState(connection?.refused ?? null);
  const sampleReview = useSampleReview(!connection && ownStep === "review" && !invoicePieceShown("email") ? draft : null, business, () => sample?.onIssue(draft));
  const reviewer = connection ?? sampleReview;
  const review = reviewer.review.kind !== "idle" ? reviewer.review : null, step: EditorStep = review ? "review" : ownStep;
  const sending = review?.kind === "issuing" || review?.kind === "lost";
  if (connection && connection.adopted !== adopted) { setAdopted(connection.adopted); setDraft(initial); setAddingCustomer(false); }
  const live = useLiveAmounts({ key: amountsKey(draft), saved: connection?.savedInput && connection.amounts ? { key: amountsKey(connection.savedInput), amounts: connection.amounts } : null, paused: !connection || step === "review", ask: signal => connection!.askAmounts(draft, signal), clock: connection?.clock });
  const locked = Boolean(connection?.busy || connection?.blocked);
  // What the person sees during a save is what was sent.
  const edit = (change: (current: InvoicePreview) => InvoicePreview) => { if (!locked) setDraft(change); };
  const open = (next: EditorStep, fromReview: boolean, field: string | null) => {
    const line = field ? lineField(field) : null;
    if (line) setChosenLine(line[0]);
    setReturning(fromReview); setStep(next); setCustomerForm(null); setArrival(({ count }) => ({ count: count + 1, field }));
  };
  if (connection && connection.refused !== refused) {
    const wrong = connection.refused ? firstWrong(connection.fieldErrors, step === "customer" && addingCustomer) : null;
    setRefused(connection.refused);
    if (wrong) open(wrong.step, returning || toReview, wrong.field);
  }
  const goTo = (next: EditorStep, fromReview = false, field: string | null = null) => { if (review) reviewer.onLeaveReview(); open(next, fromReview, field); };
  const line = draft.items.find(item => item.id === chosenLine) ?? draft.items[0];
  // What a step says first. It takes the focus when no field needs it.
  const saying = useRef<HTMLElement | null>(null), holdSaying = (node: HTMLElement | null) => { saying.current = node; };
  const refusal = connection ? { errors: connection.fieldErrors, input: connection.errorInput ?? connection.savedInput ?? initial } : own;
  const standing = refusal ? stillRefused(refusal.errors, refusal.input, draft) : {};
  const needsTaxId = needsBuyerTaxId(draft.documentType, standing[customerPath("taxId")]);
  const reported = (field: string) => standing[field] ? fieldReason(t, field, standing[field], locale) : null;
  const customerError = (key: "id" | CustomerField) => reported(key === "id" ? "customer_id" : customerPath(key));
  const formOnly = showsForm(draft.customer, addingCustomer, customerError);
  if (step === "customer" && formOnly && !customerForm) setCustomerForm("itself");
  // Each step starts at its top. What the person has to answer first takes the focus, and on a phone nothing opens the keyboard before a tap.
  const enter = useEffectEvent(() => {
    const scroller = saying.current?.closest(".overflow-y-auto");
    if (scroller) scroller.scrollTop = 0;
    if (step !== "review" && (focusField(arrival.field ? document.getElementById(controlId(arrival.field)) : null) || focusInvalid(page.current))) return;
    const start = step === "customer" && !draft.customer.id && !isBelowDesktop ? "invoice-customer-search" : step === "items" && line && !line.description.trim() ? controlId(linePath(line.id, "description")) : null;
    ((start ? document.getElementById(start) : null) ?? saying.current)?.focus({ preventScroll: true });
  });
  useEffect(() => enter(), [step, arrival]);
  const news = review && hasNews(review) ? review.kind : null;
  useEffect(() => { if (news) enter(); }, [news]);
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
  // A step that Revisar opened is checked on both ways out. Step 1 has a way back inside it: from the form of a new customer to the search, and from «Editar» to the card.
  const submit = () => (document.getElementById(formId) as HTMLFormElement | null)?.requestSubmit();
  const toSearch = () => { setDraft(current => ({ ...current, customer: NOBODY })); setAddingCustomer(false); goTo("customer"); };
  const back = step !== "review" && returning ? submit : step !== "customer" ? () => goTo(EDITOR_STEPS[EDITOR_STEPS.indexOf(step) - 1])
    : addingCustomer ? toSearch : customerForm === "card" && !formOnly ? () => goTo("customer") : null;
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
  const save = (proceed?: () => void) => {
    saveNewCustomer(draft); setToReview(false);
    onSave(draft, { newCustomer: Boolean(connection) && addingCustomer, proceed });
  };
  const changed = invoiceKey(draft) !== invoiceKey(initial);
  const { setDirty, leave, question } = useLeaveQuestion(onClose, { title: word("unsaved"), description: word("leave_note"), label: word("save_draft"), onSave: save });
  useLayoutEffect(() => setDirty(changed), [setDirty, changed]);
  // A request in flight answers into the panel that sent it, so the panel stays until it does.
  const close = () => { if (!connection?.busy && review?.kind !== "issuing" && leave()) onClose(); };
  const tabbed = !connection && step === "review" && !review;
  const links = <nav className={styles.reviewEditLinks} aria-label={word("edit")}>{EDITOR_STEPS.filter(candidate => candidate !== "review").map(candidate => <button type="button" className={quietButtonClass} key={candidate} onClick={() => goTo(candidate, true)}>{word(`editor_step_${candidate}`)}</button>)}</nav>;
  const copy = review && "copy" in review ? review.copy : null;
  const beside = wide && !isBelowDesktop;
  // The copy of the server has the Business, so nothing asks for it while a copy is here or on its way.
  const issuer = useInvoiceIssuer((beside || review !== null) && !copy && review?.kind !== "checking", connection?.askIssuer);
  const typed = (amounts: DraftAmounts | null) => paperFromDraft(draft, { business, seller: issuer, amounts });
  const sheet = !connection ? null : copy ? paperFromCopy(copy, draft) : typed(live.amounts);
  const room = connection && !copy && live.room ? typed(live.room) : null;
  // Nobody knows yet whether a lost send went out, so nothing offers a change. While a request runs the pencils stay and do nothing.
  const pencils = review && review.kind !== "lost" ? (part: FieldStep) => { if (!locked && !sending) goTo(part, true); } : undefined;
  const goesOut = review !== null && ["checking", "ready", "issuing"].includes(review.kind);
  const paper = sheet ? <InvoicePaper paper={sheet} room={room} active={review && !goesOut ? undefined : step} onEdit={pencils} /> : <InvoiceDocument invoice={draft} business={business} activeSection={beside ? step : undefined} />;
  const netIn = (amounts: DraftAmounts | null, item: InvoicePreview["items"][number]) => amounts?.line_amounts.find(({ id }) => id === item.id)?.net ?? null;
  const netOf = (item: InvoicePreview["items"][number]) => {
    if (connection) return netIn(live.amounts, item);
    const amounts = invoiceLineAmounts(item);
    return amounts && amounts.subtotal - amounts.discount;
  };
  const total = sheet ? sheet.total : invoiceAmounts(draft)?.total ?? null;
  const taxed = draft.items.some(item => item.taxTreatment ? item.taxTreatment === "taxable" : Number(item.tax) > 0);
  const totalBlock = <p className={`mr-auto ${frame.total}`}><small>{taxed ? word("total_with_tax") : t("business.terms.total")}</small><strong><InvoiceAmount amount={total} was={room?.total} currency={draft.currency} /></strong></p>;
  const nextButton = <PanelButton type="submit" form={formId} blocked={locked} className={step === "customer" ? undefined : BESIDE_TOTAL}>{word("next")}</PanelButton>;
  const complete = () => { const missing = review?.kind === "fields" ? firstWrong(review.errors) : null; goTo(missing?.step ?? "customer", true, missing?.field); };
  // An Editor cannot change the Business, so there is nothing to press.
  const primary = review && (review.kind !== "issuer" || reviewer.canManage) ? <ReviewPrimary view={review} className={!isBelowDesktop ? "w-full" : goesOut ? BESIDE_TOTAL : ""} onPress={reviewer.onPress} onIssue={reviewer.onIssue} onCheck={reviewer.onCheck} onBusiness={reviewer.onBusiness} onComplete={complete} onRetry={() => reviewer.onReview(draft, { newCustomer: addingCustomer })} /> : null;
  // On Revisar the way back waits as the X does, without fading.
  const backButton = !back || review?.kind === "lost" ? null : <PanelButton tone="secondary" blocked={locked || sending} className={review ? "opacity-100!" : undefined} onClick={back}>{t("common.back")}</PanelButton>;
  const foot = isBelowDesktop
    ? step === "review" ? primary && { buttons: <>{goesOut ? totalBlock : null}{primary}</> } : { buttons: <>{step === "customer" ? null : totalBlock}{nextButton}</> }
    : step === "review" ? backButton && { buttons: backButton } : { keep: <PanelButton tone="secondary" className="mr-auto" busy={connection?.busy} blocked={connection?.blocked} onClick={() => save()}>{word("save_draft")}</PanelButton>, buttons: <>{backButton}{nextButton}</> };
  return <>
  <InvoiceEditorFrame step={step} source={connection ? "connected" : "preview"} busy={connection?.busy} wide={wide} onWide={setWide} onBack={isBelowDesktop && back && backButton ? () => { if (!locked && !sending) back(); } : null} onClose={close} foot={foot}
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
      <div key={`${step}-${arrival.count}`} className={review ? `${frame.step} ${frame.review}` : frame.step}>
        {review ? <InvoiceReviewStep words={holdSaying} view={review} invoice={draft} canManage={reviewer.canManage} primary={isBelowDesktop ? null : primary} paper={beside ? null : paper} onStep={(target, field) => goTo(target, true, field)} /> : <div>
          <h3 ref={holdSaying} tabIndex={-1} className={frame.heading}>{word(step === "customer" ? "editor_customer_heading" : step === "review" ? "editor_review_heading" : `editor_step_${step}`)}</h3>
          {step === "items" && (!connection || invoicePieceShown("currency") || initial.currency !== "DOP") ? <div id={controlId("currency")}><ToolbarPicker label={word("currency")} value={draft.currency}>{close => CURRENCIES.map(currency => <button key={currency} type="button" className={styles.option} onClick={() => { edit(current => ({ ...current, currency })); close(); }}>{currency}</button>)}</ToolbarPicker>{reported("currency") ? <InvoiceNote tone="error">{reported("currency")}</InvoiceNote> : null}</div> : null}
          {step === "review" ? <p className={frame.under}>{word("editor_help_review")}</p> : null}
        </div>}
        {step === "customer" ? <InvoiceCustomerStep id={formId} customers={customers} search={connection?.searchCustomers} text={searched} onText={setSearched} form={customerForm !== null} onEdit={() => setCustomerForm("card")} customer={draft.customer} kind={addingCustomer ? "new" : draft.customer.id === ONLY_IN_INVOICE ? "invoice" : "saved"} locked={locked} needsTaxId={needsTaxId} errorOf={customerError} checkPhone={connection?.checkPhone}
          onField={(key, value) => edit(current => ({ ...current, customer: { ...current.customer, [key]: value } }))} onCustomer={(customer, isNew) => { edit(current => ({ ...current, customer })); setAddingCustomer(isNew); }} onNext={customer => { const chosen = { ...draft, customer }; setDraft(chosen); next(chosen); }} />
        : step === "items" ? <><InvoiceLinesStep id={formId} items={draft.items} currency={draft.currency} open={line?.id ?? ""} locked={locked} included={draft.fiscalInput.tax_inclusion === "included"} netOf={netOf} netBefore={item => netIn(live.room, item)} reported={reported}
          onOpen={setChosenLine} onItems={change => edit(current => ({ ...current, items: change(current.items) }))} onKind={kind => connection?.onKind(kind)} onNext={next} />{connection ? null : <p className={styles.muted}>{word("tax_note")}</p>}</>
        : step === "terms" ? <InvoiceTermsStep id={formId} invoice={draft} example={!connection} locked={locked} needsTaxId={needsTaxId} field={arrival.field} reported={reported} onChange={edit} onNext={invoice => { setDraft(invoice); next(invoice); }} />
        : !invoicePieceShown("email") ? null : <form id={formId} noValidate onSubmit={event => { event.preventDefault(); if (!locked && !connection) prepareEmail(); }}><fieldset className={styles.formCard} disabled={locked}>
        {connection ? null : links}
        <FormField id="invoice-email-to" label={word("email_to")} value={email.to} type="email" autoComplete="off" maxLength={emailAddress.max_length} placeholder={word("placeholder_email")} error={emailChecks.errorOf("to")} onBlur={() => emailChecks.blur("to")} reserveMessages={[word("error_email")]} onChange={event => updateEmail("to", event.target.value)} />
        <FormField id="invoice-email-cc" label={word("email_cc")} value={email.cc} autoComplete="off" maxLength={CC_LINE_LENGTH} placeholder={word("email_cc_placeholder")} error={emailChecks.errorOf("cc")} onBlur={() => emailChecks.blur("cc")} reserveMessages={[word("error_email_cc")]} onChange={event => updateEmail("cc", event.target.value)} />
        <label className={fieldLabelClass} htmlFor="invoice-email-message">{word("email_message")}<textarea id="invoice-email-message" rows={3} className={fieldClass} maxLength={limits.invoice.message} value={email.message} placeholder={word("email_message_placeholder")} onChange={event => updateEmail("message", event.target.value)} /><span className={styles.counter}>{email.message.length}/{limits.invoice.message}</span></label>
        {connection ? null : <div className={styles.reviewSubmit}>
          <button className={`${primaryButtonClass} min-h-12`} type="submit">{word("email_save_preparation")}</button>
          <p className={styles.muted}>{word("email_local_boundary")}</p>
        </div>}
        </fieldset></form>}
      </div>
    </div>
  </InvoiceEditorFrame>
    {question}
  </>;
}
