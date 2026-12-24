"use client";

import { useEffect, useId, useRef, useState, type ReactNode, type RefObject } from "react";
import { ArrowLeft, ChevronRight, Copy, HandHeart, LoaderCircle, Send, Users, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import emailAddress from "@cuadrao/shared/email-address.json";
import { emailAddressValid } from "@/lib/email-address";
import { useModalSurface } from "@/components/layout/useModalSurface";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import BottomSheet from "@/components/ui/BottomSheet";
import { FormField, useFieldChecks } from "@/components/ui/FormField";
import { fieldNoteTone } from "@/components/ui/form-field";
import { withViewportPortal } from "@/components/ui/withViewportPortal";
import { primaryButtonClass, quietButtonClass } from "@/components/business-app/business-ui";
import { CopyButton } from "@/components/business-app/foundation/CopyButton";
import { BusinessSkeletonBar } from "@/components/business-app/business-skeletons";
import { personalInvitationFailure, type PersonalInvitationPage, type PersonalInvitationSource } from "@/lib/personal-invitations";
import { normalizeApiLanguage } from "@/lib/argus-api";
import { inlineFailureTextClass } from "@/lib/failure-treatment";
import { localeForLanguage, normalizeEnabledLanguage } from "@/lib/language-features";
import styles from "./cuadrao-invitation-preview.module.css";

type Props = {
  source: PersonalInvitationSource;
  onClose: () => void;
  returnFocusRef: RefObject<HTMLElement | null>;
};

function DesktopSurface({ children, title, onClose, returnFocusRef }: { children: ReactNode; title: string; onClose: () => void; returnFocusRef: RefObject<HTMLElement | null> }) {
  const id = useId();
  const panel = useRef<HTMLDivElement>(null);
  const close = useRef<HTMLButtonElement>(null);
  const { t } = useTranslation();
  useModalSurface({ isOpen: true, overlayId: id, containerRef: panel, initialFocusRef: close, returnFocusRef, onDismiss: onClose });
  return <div className={styles.scrim}>
    <button type="button" tabIndex={-1} aria-label={t("common.close")} className={styles.backdrop} onClick={onClose} />
    <div ref={panel} role="dialog" aria-modal="true" aria-label={title} className={styles.dialog} data-testid="cuadrao-invitation-dialog">
      <button ref={close} type="button" aria-label={t("common.close")} className={styles.close} onClick={onClose}><X size={20} aria-hidden="true" /></button>
      {children}
    </div>
  </div>;
}
const DesktopModal = withViewportPortal(DesktopSurface);

export default function CuadraoInvitation({ source, onClose, returnFocusRef }: Props) {
  const { t, i18n } = useTranslation();
  const { isBelowDesktop } = useResponsiveLayout();
  const id = useId();
  const [view, setView] = useState<"compose" | "history">("compose");
  const [email, setEmail] = useState("");
  const [sentEmail, setSentEmail] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [copyFailed, setCopyFailed] = useState(false);
  const [answer, setAnswer] = useState<PersonalInvitationPage | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [morePending, setMorePending] = useState(false);
  const [moreFailed, setMoreFailed] = useState(false);
  const [sendError, setSendError] = useState<ReturnType<typeof personalInvitationFailure> | null>(null);
  const alive = useRef(false);
  const flight = useRef(false);
  const firstRead = useRef<Promise<PersonalInvitationPage> | null>(null);
  const command = useRef<{ email: string; key: string } | null>(null);
  const emailRef = useRef<HTMLInputElement>(null);
  const linkRef = useRef<HTMLInputElement>(null);
  const backRef = useRef<HTMLButtonElement>(null);
  const historyRef = useRef<HTMLButtonElement>(null);
  const moveFocus = useRef(false);
  const normalEmail = email.trim().toLowerCase();
  const checks = useFieldChecks({ email: () => {
    if (!emailAddressValid(normalEmail)) return t("cuadrao_invitation.email_invalid");
    return null;
  } }, { email });
  const fieldError = sendError === "cuadrao_invitation.email_invalid" || sendError === "cuadrao_invitation.email_duplicate";
  const locale = localeForLanguage(normalizeEnabledLanguage(i18n.resolvedLanguage));
  const date = new Intl.DateTimeFormat(locale, { day: "numeric", month: "short" });
  const title = t(view === "compose" ? "cuadrao_invitation.title" : "cuadrao_invitation.history_title");

  useEffect(() => {
    alive.current = true;
    let current = true;
    firstRead.current ??= source.read();
    void firstRead.current.then((page) => { if (current) setAnswer(page); }, () => { if (current) setLoadFailed(true); });
    return () => { current = false; alive.current = false; };
  }, [source]);
  useEffect(() => {
    if (!moveFocus.current) return;
    (view === "history" ? backRef.current : historyRef.current)?.focus();
    moveFocus.current = false;
  }, [view]);
  const changeView = (next: "compose" | "history") => { moveFocus.current = true; setView(next); };
  const close = () => { onClose(); returnFocusRef.current?.focus(); };
  const retryLoad = async () => {
    if (flight.current) return;
    flight.current = true;
    setLoadFailed(false);
    try {
      const page = await source.read();
      if (alive.current) setAnswer(page);
    } catch { if (alive.current) setLoadFailed(true); }
    finally { flight.current = false; }
  };
  const loadMore = async () => {
    if (!answer?.next_cursor || flight.current) return;
    flight.current = true;
    setMorePending(true);
    setMoreFailed(false);
    try {
      const page = await source.read(answer.next_cursor);
      if (alive.current) setAnswer({ ...page, history: [...answer.history, ...page.history] });
    } catch { if (alive.current) setMoreFailed(true); }
    finally {
      flight.current = false;
      if (alive.current) setMorePending(false);
    }
  };
  const send = async () => {
    if (flight.current || !answer) return;
    if (!checks.submit()) { emailRef.current?.focus(); return; }
    flight.current = true;
    setSending(true);
    setSentEmail(null);
    setSendError(null);
    if (command.current?.email !== normalEmail) command.current = { email: normalEmail, key: crypto.randomUUID() };
    try {
      const page = await source.send({ email: normalEmail, language: normalizeApiLanguage(i18n.resolvedLanguage ?? i18n.language), idempotency_key: command.current.key });
      command.current = null;
      if (!alive.current) return;
      setAnswer(page);
      setMoreFailed(false);
      setEmail("");
      checks.reset();
      setSentEmail(normalEmail);
    } catch (error) {
      // An interrupted response keeps its key. An explicit refusal is a new attempt
      // only when the server knows another send is safe.
      const status = (error as { status?: number } | null)?.status;
      if (status === 502 || status === 409 || status === 429 || status === 422 || status === 400) command.current = null;
      if (alive.current) setSendError(personalInvitationFailure(error));
    } finally {
      flight.current = false;
      if (alive.current) { setSending(false); emailRef.current?.focus(); }
    }
  };

  const content = <div className={styles.content} data-testid="cuadrao-invitation-content" aria-busy={(!answer && !loadFailed) || sending || morePending}>
    {view === "compose" ? <>
      <header className={styles.intro}>
        <HandHeart className={styles.art} size={48} strokeWidth={1.5} aria-hidden="true" />
        <h2 className={styles.title}>{t("cuadrao_invitation.title")}</h2>
        <p>{t("cuadrao_invitation.subtitle")}</p>
      </header>
      <div className={styles.fieldRow}>
        <div className="relative"><FormField ref={linkRef} id={`${id}-link`} label={t("cuadrao_invitation.link_label")} value={answer?.link ?? ""} readOnly disabled={!answer} reserveMessages={[]} error={copyFailed ? t("cuadrao_invitation.copy_failed") : null} onFocus={(event) => event.currentTarget.select()} />
          {!answer && !loadFailed ? <BusinessSkeletonBar className="pointer-events-none absolute bottom-4 left-3 h-3 w-2/3" /> : null}
        </div>
        <div className={styles.copyAction} onClickCapture={() => setCopyFailed(false)}>{answer ? <CopyButton value={answer.link} label={t("cuadrao_invitation.copy")} copiedLabel={t("cuadrao_invitation.copied")} failedLabel={t("cuadrao_invitation.copy_failed")} onFailed={() => { setCopyFailed(true); linkRef.current?.focus(); linkRef.current?.select(); }} className={`${primaryButtonClass} ${styles.action}`}>{t("cuadrao_invitation.copy")}</CopyButton> : <button type="button" disabled className={`${primaryButtonClass} ${styles.action}`}><Copy size={16} aria-hidden="true" />{t("cuadrao_invitation.copy")}</button>}</div>
      </div>
      <form noValidate aria-busy={sending} className={styles.fieldRow} onSubmit={(event) => { event.preventDefault(); void send(); }}>
        <FormField ref={emailRef} id={`${id}-email`} label={t("cuadrao_invitation.email_label")} type="email" autoComplete="off" inputMode="email" maxLength={emailAddress.max_length} placeholder={t("cuadrao_invitation.email_placeholder")} value={email} required disabled={!answer} readOnly={sending} error={sendError && fieldError ? t(sendError) : checks.errorOf("email")} success={!sendError && checks.isValid("email") ? t("cuadrao_invitation.email_valid") : undefined} hint={sentEmail ? <span data-testid="personal-invitation-confirmation" className={`min-w-0 [overflow-wrap:anywhere] ${fieldNoteTone.success}`}>{t("cuadrao_invitation.sent_confirmation", { email: sentEmail })}</span> : undefined} reserveMessages={[t("cuadrao_invitation.email_invalid"), t("cuadrao_invitation.email_duplicate"), t("cuadrao_invitation.email_valid")]} onBlur={() => checks.blur("email")} onChange={(event) => { setEmail(event.target.value); setSentEmail(null); setSendError(null); }} />
        <button type="submit" disabled={sending || morePending || !answer} className={`${primaryButtonClass} ${styles.action}`}>
          {sending ? <LoaderCircle size={16} className={styles.spinner} aria-hidden="true" /> : <Send size={16} aria-hidden="true" />}{t(sending ? "cuadrao_invitation.sending" : "cuadrao_invitation.send")}
        </button>
      </form>
      {sendError && !fieldError ? <p role="alert" className={`mt-2 ${inlineFailureTextClass}`}>{t(sendError)}</p> : null}
      {loadFailed ? <div className="mt-3 space-y-2"><p role="alert" className={inlineFailureTextClass}>{t("cuadrao_invitation.load_failed")}</p><button type="button" className={quietButtonClass} onClick={() => void retryLoad()}>{t("common.retry")}</button></div> : null}
      <div className={styles.divider}><span>{t("cuadrao_invitation.summary")}</span></div>
      <div className={styles.summary}>
        <div><strong data-testid="referral-sent-count">{answer ? answer.sent : loadFailed ? "-" : <BusinessSkeletonBar className="h-7 w-10" />}</strong><span>{t("cuadrao_invitation.sent")}</span></div>
        <div><strong data-testid="referral-joined-count">{answer ? answer.joined : loadFailed ? "-" : <BusinessSkeletonBar className="h-7 w-10" />}</strong><span>{t("cuadrao_invitation.joined")}</span></div>
        <Users size={36} strokeWidth={1.5} aria-hidden="true" />
      </div>
      <button ref={historyRef} type="button" disabled={sending || !answer} className={`${quietButtonClass} ${styles.historyLink}`} onClick={() => changeView("history")}>{t("cuadrao_invitation.history_title")}<ChevronRight size={16} aria-hidden="true" /></button>
      <p className={styles.note}>{t("cuadrao_invitation.separate_business")}</p>
    </> : <>
      <button ref={backRef} type="button" className={`${quietButtonClass} ${styles.back}`} onClick={() => changeView("compose")}><ArrowLeft size={16} aria-hidden="true" />{t("cuadrao_invitation.back")}</button>
      <h2 className={styles.historyTitle}>{t("cuadrao_invitation.history_title")}</h2>
      {answer?.history.length ? <ul className={styles.history}>{answer.history.map((row) => <li key={row.id}>
        <div><strong>{row.email}</strong><time dateTime={row.created_at}>{date.format(new Date(row.created_at))}</time></div>
        <span>{t(`cuadrao_invitation.status_${row.status}`)}</span>
      </li>)}</ul> : <div className={styles.empty}><Users size={32} strokeWidth={1.5} aria-hidden="true" /><h3>{t("cuadrao_invitation.history_empty_title")}</h3><p>{t("cuadrao_invitation.history_empty_body")}</p></div>}
      {moreFailed ? <p role="alert" className={inlineFailureTextClass}>{t("cuadrao_invitation.load_failed")}</p> : null}
      {answer?.next_cursor ? <button type="button" className={`${quietButtonClass} ${styles.historyLink}`} disabled={morePending} onClick={() => void loadMore()}>{morePending && <LoaderCircle size={16} className={styles.spinner} aria-hidden="true" />}{t(moreFailed ? "common.retry" : "business.activity_feed.load_more")}</button> : null}
      <p className={styles.note}>{t("cuadrao_invitation.separate_business")}</p>
    </>}
  </div>;
  return isBelowDesktop ? <BottomSheet isOpen onClose={close} title={title} titleHidden closeLabel={t("common.close")} snaps="fit" fitUpTo="full"><div className={styles.sheet}>{content}</div></BottomSheet> : <DesktopModal title={title} onClose={close} returnFocusRef={returnFocusRef}>{content}</DesktopModal>;
}
