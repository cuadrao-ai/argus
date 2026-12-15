"use client";

import { useContext, useEffect, useEffectEvent, useId, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { Briefcase, ChevronRight, Clock, ExternalLink, Inbox, Info, LoaderCircle, MessageCirclePlus } from "lucide-react";
import Image from "next/image";
import { useTranslation } from "react-i18next";
import { BusinessContext } from "@/components/business-app/business-context";
import { primaryButtonClass, secondaryButtonClass } from "@/components/business-app/business-ui";
import { CHANNEL_ICON } from "@/components/business-app/foundation/channel-icons";
import SettingsSurface, { useInSettingsWindow, useSettingsStep } from "@/components/settings/SettingsSurface";
import WhatsAppHeldFiles from "./WhatsAppHeldFiles";
import { usePersonCache } from "@/components/business-app/read-cache-context";
import { WHATSAPP_LINK_CHANGED, useWorkspaceChanged } from "@/components/business-app/workspace-changes";
import CopyCodeButton from "@/components/settings/CopyCodeButton";
import { normalizeEnabledLanguage, type ArgusLanguage } from "@/lib/language-features";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { formatRelativeTime, isRelativeTimestamp } from "@/components/business-app/business-format";
import { formatRnc } from "@/lib/rnc-status";
import { inlineFailureTextClass } from "@/lib/failure-treatment";
import { onNoticesChanged } from "@/lib/notice-nudges";
import {
  createWhatsAppLinkCode, getWhatsAppLink, unlinkWhatsApp, whatsAppLinkProblem,
  type WhatsAppLinkCode, type WhatsAppLinkProblem, type WhatsAppLinkStatus,
} from "@/lib/whatsapp-link-api";

const muted = "text-sm leading-5 text-[#56635e] dark:text-white/70";
const box = "flex items-start gap-3 rounded-surface bg-[#F7F5EE] p-4 dark:bg-[#1f2225]";
const title = "text-base font-medium";
const number = "inline-grid h-6 w-6 shrink-0 place-items-center rounded-full border border-[var(--surface-divider)] text-[13px] tabular-nums";
const key = (name: string) => `settings.whatsapp.${name}`;

function Intro({ blocked, disclosure }: { blocked: boolean; disclosure?: string }) {
  const { t } = useTranslation();
  const setupHeading = useId();
  const WhatsApp = CHANNEL_ICON.whatsapp;
  return <>
    <div className="flex items-start gap-4">
      <span className="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-[#F7F5EE] dark:bg-[#1f2225]"><WhatsApp size={24} aria-hidden="true" /></span>
      <div className="space-y-1"><h3 className={title}>{t(key("intro_title"))}</h3><p className={muted}>{t(key("intro_body"))}</p>
        {!blocked && <p className={muted}>{t(key("intro_held"))}</p>}
      </div>
    </div>
    {blocked ? <>
      <div className={box} role="status"><Info size={20} className="shrink-0" aria-hidden="true" /><div>
        <h3 id={setupHeading} className={title}>{t(key("setup_title"))}</h3><p className={`${muted} mt-1`}>{t(key("setup_body"))}</p>
      </div></div>
      <ol aria-labelledby={setupHeading} className="divide-y divide-[var(--surface-divider)] rounded-surface bg-[#F7F5EE] px-4 dark:bg-[#1f2225]">
        {["fiscal_identity", "receipt_reading"].map((step, i) => <li key={step} className="flex items-center gap-3 py-3">
          <span className={number} aria-hidden="true">{i + 1}</span>{t(`business.home_setup.steps.${step}.title`)}
        </li>)}
      </ol>
    </> : <div className={box}><MessageCirclePlus size={20} className="shrink-0" aria-hidden="true" /><p className={muted}>{disclosure}</p></div>}
  </>;
}

function QR({ code, expired = false }: { code: WhatsAppLinkCode; expired?: boolean }) {
  const { t } = useTranslation();
  if (!code.qr_data_url) return null;
  return <div className="relative hidden shrink-0 self-start overflow-hidden rounded-item border border-[var(--surface-divider)] bg-white tablet:block">
    <Image src={code.qr_data_url} unoptimized width={148} height={148} alt={expired ? "" : t(key("scan_title"))} className={expired ? "opacity-20" : undefined}/>
    {expired && <Clock aria-hidden="true" className="absolute top-1/2 left-1/2 h-10 w-10 -translate-1/2 rounded-full border bg-white p-2 text-[#56635e]" />}
  </div>;
}

function CodeMessage({ code, expired = false }: { code: WhatsAppLinkCode; expired?: boolean }) {
  return <div className="flex min-h-11 items-center gap-2 rounded-item border border-[var(--surface-divider)] py-1 pr-1 pl-3">
    <code data-testid="whatsapp-link-message" className={`min-w-0 flex-1 break-all font-mono tracking-wide ${expired ? "text-[#85918c] line-through" : "select-all"}`}>{code.message_text}</code>
    {!expired && <CopyCodeButton text={code.message_text} />}
  </div>;
}

function OpenWhatsApp({ url, mobile = false }: { url: string; mobile?: boolean }) {
  const { t } = useTranslation();
  return <a href={url} target="_blank" rel="noopener noreferrer" className={mobile ? `${primaryButtonClass} w-full tablet:hidden` : `${secondaryButtonClass} shrink-0 whitespace-nowrap max-tablet:hidden`}>
    {t(key("open"))}<ExternalLink size={16} aria-hidden="true" />
  </a>;
}

function Waiting({ code, seconds }: { code: WhatsAppLinkCode; seconds: number }) {
  const { t } = useTranslation();
  const time = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  return <>
    {code.wa_me_url && <>
      <div className="space-y-3 tablet:hidden"><h3 className={title}>{t(key("mobile_title"))}</h3>
        <p className={muted}>{t(key("mobile_steps"))}</p><OpenWhatsApp url={code.wa_me_url} mobile />
      </div>
      <h3 className={`${title} hidden tablet:block`}>{t(key("scan_title"))}</h3>
    </>}
    <div className="flex gap-6">
      <QR code={code} /><div className="min-w-0 flex-1 space-y-4">
        {code.qr_data_url && <ol className="hidden space-y-3 text-sm tablet:block">
          {["scan_camera", "scan_send", "scan_return"].map((step, i) => <li key={step} className="flex gap-3">
            <span className={number} aria-hidden="true">{i + 1}</span>{t(key(step))}
          </li>)}
        </ol>}
        <div className="flex items-center gap-2 text-sm"><LoaderCircle size={18} aria-hidden="true" className="text-[var(--cuadrao-green)] motion-safe:animate-spin" />
          <span role="status">{t(key("waiting"))}</span><span role="timer" className={`${muted} ml-auto tabular-nums`}>{t(key("expires_in"), { time })}</span>
        </div>
      </div>
    </div>
    <div className="space-y-2">
      <p className={muted}>{t(key("send_steps"))}</p><CodeMessage code={code} />
    </div>
  </>;
}

const countChip = "inline-flex h-[22px] items-center rounded bg-[#f2e8c9] px-[7px] font-sans text-[13px] leading-none font-medium text-[#735c14] tabular-nums dark:bg-[#f6e7c1]/14 dark:text-[#f6e7c1]";
type HeldRowProps = { count: number; onOpen: () => void; buttonRef: RefObject<HTMLButtonElement | null> };

function HeldFilesRow({ count, onOpen, buttonRef }: HeldRowProps) {
  const { t } = useTranslation();
  if (!count) return null;
  const label = t(key("held_title"));
  return (
    <button ref={buttonRef} type="button" onClick={onOpen} aria-label={label}
      className="flex min-h-14 w-full items-center gap-3 rounded-surface border border-dashed border-[#A39E90] py-2 pr-3.5 pl-4 text-left hover:bg-black/[0.03] focus-visible:outline-2 focus-visible:outline-[var(--cuadrao-green)] dark:border-white/30 dark:hover:bg-white/5">
      <Inbox size={18} aria-hidden="true" className="shrink-0 text-[#56635e] dark:text-white/70" />
      <span className="min-w-0 flex-1">
        <span className="block">{label}</span>
        <span className={`block ${muted}`}>{t(key("held_help"))}</span>
      </span>
      <span className={countChip}>{count}</span>
      <ChevronRight size={18} aria-hidden="true" className="shrink-0 text-[#56635e] dark:text-white/70" />
    </button>
  );
}

function WhatsAppLinkedDetails({ status, heldRow }: { status: WhatsAppLinkStatus; heldRow: ReactNode }) {
  const { t, i18n } = useTranslation();
  const locale = i18n.resolvedLanguage || i18n.language;
  const now = new Date();
  const stamp = formatRelativeTime(status.linked_at, locale, now);
  const WhatsApp = CHANNEL_ICON.whatsapp;
  const receivingTitle = t(key("receiving_title"));
  return <>
    <section className="flex items-center gap-3.5 rounded-surface bg-[#F7F5EE] p-4 dark:bg-[#1f2225]">
      <span className="grid size-11 shrink-0 place-items-center"><WhatsApp size={24} aria-hidden="true" /></span>
      <div className="min-w-0 flex-1">
        <h3 className="text-base leading-6 font-medium tabular-nums">{t(key("linked"), { last4: status.last4 })}</h3>
        {status.linked_at && stamp && <time dateTime={status.linked_at} className={`block ${muted}`}>
          {isRelativeTimestamp(status.linked_at, now)
            ? t(key("linked_relative"), { relativeTime: stamp })
            : t(key("linked_date"), { date: locale.startsWith("es") ? stamp.toLocaleLowerCase(locale) : stamp })}
        </time>}
      </div>
    </section>
    {heldRow}
    <section className="space-y-2">
      <div>
        <h3 className="text-base font-medium">{receivingTitle}</h3>
        <p className={`${muted} mt-1`}>{t(key("routing_help"))}</p>
      </div>
      {status.receiving_businesses.length > 0 && <ul aria-label={receivingTitle} className="overflow-hidden rounded-surface bg-[#F7F5EE] dark:bg-[#1f2225]">
        {status.receiving_businesses.map(({ space_id, name, tax_id }) => (
          <li key={space_id} className="relative flex min-h-14 items-center gap-3 px-4 py-2 not-first:before:absolute not-first:before:inset-x-0 not-first:before:top-0 not-first:before:left-4 not-first:before:border-t not-first:before:border-[#172b26]/12 dark:not-first:before:border-white/10">
            <span className="grid size-8 shrink-0 place-items-center rounded-item bg-[#E8E6DE] text-[#3d4a45] dark:bg-white/8 dark:text-white/80"><Briefcase size={16} aria-hidden="true" /></span>
            <div className="min-w-0 break-words"><p>{name}</p><p className={`${muted} tabular-nums`}>{t(`business.dgii.tax_id_${tax_id.type}`)} {formatRnc(tax_id.value)}</p></div>
          </li>
        ))}
      </ul>}
      <p className={muted}>{t(key("receiving_hint"))}</p>
    </section>
  </>;
}

type Frame = { onClose: () => void; onBack?: () => void; backLabel?: string };
/** The link's state depends on the language its disclosure is written in. */
const keptLink = (language: ArgusLanguage) => ["whatsapp-link", language];
type Issued = { code: WhatsAppLinkCode; seconds: number; expired: boolean; language: ArgusLanguage; token: string };
const remaining = (expires: string) => Math.max(0, Math.ceil((Date.parse(expires) - Date.now()) / 1000));

/**
 * The one order of everything that reads or changes the link. A read takes a turn when it leaves,
 * and its answer or failure reaches the screen only while no later turn has.
 */
function linkTurns() {
  let taken = 0;
  let landed = 0;
  return {
    /** Returns the check a read makes when it comes back. A read that was stopped never passes it. */
    leave(signal: AbortSignal) {
      const turn = ++taken;
      return () => {
        if (signal.aborted || turn < landed) return false;
        landed = turn;
        return true;
      };
    },
    /** The person's own act is later than every read still out. */
    overtake() { landed = ++taken; },
  };
}

/** `heldFiles` opens straight on Archivos sin negocio, as the bell's notice asks. */
export default function WhatsAppLinkModal({ heldFiles = false, ...frame }: Frame & { heldFiles?: boolean }) {
  const { t, i18n } = useTranslation();
  const inWindow = useInSettingsWindow();
  const business = useContext(BusinessContext);
  const language = normalizeEnabledLanguage(i18n.resolvedLanguage);
  const cache = usePersonCache();
  const changed = useWorkspaceChanged();
  const [turns] = useState(linkTurns);
  const [answer, setAnswer] = useState<{ language: ArgusLanguage; status: WhatsAppLinkStatus } | null>(() => {
    const kept = cache.kept<WhatsAppLinkStatus>(keptLink(language));
    return kept ? { language, status: kept } : null;
  });
  useEffect(() => { if (answer) cache.put(keptLink(answer.language), answer.status); }, [cache, answer]);
  const status = answer?.language === language ? answer.status : null;
  const [refresh, setRefresh] = useState(0);
  const [listOpen, setListOpen] = useState(heldFiles);
  // The server's count until the list reports its own; none while neither has answered.
  const [listCount, setListCount] = useState<number | null>(null);
  const heldButton = useRef<HTMLButtonElement>(null);
  const sectionBody = useRef<HTMLDivElement>(null);
  const heldLabel = t(key("held_title"));
  const listTitle = useMemo(() => listOpen ? <>
    {heldLabel}{listCount ? <span className={`ml-2 align-middle ${countChip}`}>{listCount}</span> : null}
  </> : null, [heldLabel, listOpen, listCount]);
  function backToLink() {
    turns.overtake();
    if (listCount !== null) {
      setAnswer(current => current && { ...current, status: { ...current.status, held_count: listCount } });
    }
    setListOpen(false);
    setListCount(null);
    setRefresh(value => value + 1);
    requestAnimationFrame(() => (heldButton.current ?? sectionBody.current)?.focus());
  }
  useSettingsStep(listTitle, backToLink);
  useEffect(() => {
    if (!listOpen || !inWindow) return;
    const focus = requestAnimationFrame(() => {
      const header = sectionBody.current?.closest("section[aria-labelledby], [role=dialog]")?.querySelector("header");
      header?.querySelector("button")?.focus();
    });
    return () => cancelAnimationFrame(focus);
  }, [listOpen, inWindow]);
  const [lastIssued, setIssued] = useState<Issued | null>(null);
  const issued = lastIssued?.language === language ? lastIssued : null;
  const [busy, setBusy] = useState(false);
  // `from`: an answer that lands makes a failed read's line stale. A failed action's line stays until the person acts.
  const [shown, setProblem] = useState<{ problem: WhatsAppLinkProblem; from: "read" | "action" } | null>(null);
  const problem = shown?.problem ?? null;
  const [confirmUnlink, setConfirmUnlink] = useState(false);
  const code = issued?.code;
  const closeUnavailable = useEffectEvent(frame.onClose);
  // Every read's answer reaches the screen here, so each one retires a code that can no longer link.
  const land = useEffectEvent((asked: ArgusLanguage, next: WhatsAppLinkStatus) => {
    setAnswer({ language: asked, status: next });
    setProblem((last) => (last?.from === "read" ? null : last));
    if (!issued) return;
    if (next.linked) changed(WHATSAPP_LINK_CHANGED);
    if (next.linked || !next.receiving_businesses.length || next.disclosure_token !== issued.token) setIssued(null);
  });

  useEffect(() => {
    const request = new AbortController();
    const lands = turns.leave(request.signal);
    getWhatsAppLink(language, request.signal).then((next) => {
      if (lands()) land(language, next);
    }).catch((error) => {
      if (!lands()) return;
      const failure = whatsAppLinkProblem(error);
      if (failure === "unavailable") { cache.forget(keptLink(language)); closeUnavailable(); }
      else setProblem({ problem: failure, from: "read" });
    });
    return () => request.abort();
  }, [language, refresh, cache, turns]);
  // The person's notices changed, so the count of held files may have too. A failed read here keeps the last answer.
  useEffect(() => {
    const request = new AbortController();
    const stop = onNoticesChanged(() => {
      const lands = turns.leave(request.signal);
      getWhatsAppLink(language, request.signal).then((next) => { if (lands()) land(language, next); }).catch(() => undefined);
    });
    return () => { stop(); request.abort(); };
  }, [language, turns]);

  useEffect(() => {
    if (!code) return;
    const request = new AbortController();
    let nextPoll = Date.now() + 3000;
    let reading = false;
    const tick = async () => {
      const seconds = remaining(code.expires_at);
      setIssued((current) => current?.code === code && current.seconds !== seconds ? { ...current, seconds } : current);
      const finalRead = seconds === 0;
      if (reading || (!finalRead && Date.now() < nextPoll)) return;
      if (finalRead) clearInterval(timer);
      reading = true;
      nextPoll = Date.now() + 3000;
      const lands = turns.leave(request.signal);
      try {
        const next = await getWhatsAppLink(language, request.signal);
        if (lands()) land(language, next);
      } catch (error) {
        if (!lands()) return;
        const failure = whatsAppLinkProblem(error);
        if (failure === "unavailable") {
          setIssued(null);
          closeUnavailable();
        } else {
          setProblem({ problem: failure, from: "read" });
          if (failure === "setup_required") setIssued(null);
        }
      } finally {
        reading = false;
        if (finalRead && !request.signal.aborted) {
          setIssued((current) => current?.code === code ? { ...current, expired: true } : current);
        }
      }
    };
    const timer = setInterval(tick, 1000);
    if (!remaining(code.expires_at)) void tick();
    return () => { clearInterval(timer); request.abort(); };
  }, [code, language, turns]);

  async function createCode() {
    if (!status?.disclosure || !status.disclosure_token) return;
    setBusy(true);
    try {
      const next = await createWhatsAppLinkCode(language, status.disclosure_token);
      turns.overtake();
      setIssued({ code: next, seconds: remaining(next.expires_at), expired: false, language, token: status.disclosure_token });
      setProblem(null);
    } catch (error) {
      setIssued(null);
      const failure = whatsAppLinkProblem(error);
      setProblem({ problem: failure, from: "action" });
      if (failure === "stale") {
        turns.overtake();
        cache.forget(keptLink(language));
        setAnswer(null);
        setRefresh((value) => value + 1);
      }
    } finally {
      setBusy(false);
    }
  }

  async function unlink() {
    setBusy(true);
    try {
      await unlinkWhatsApp();
      turns.overtake();
      changed(WHATSAPP_LINK_CHANGED);
      cache.drop();
      setConfirmUnlink(false);
      setAnswer(null);
      setRefresh((value) => value + 1);
      setProblem(null);
    } catch (error) {
      setProblem({ problem: whatsAppLinkProblem(error), from: "action" });
    } finally {
      setBusy(false);
    }
  }

  if (listOpen) {
    return <SettingsSurface {...frame} title={listTitle} onBack={backToLink} backLabel={t("common.back")}
      onClose={inWindow ? frame.onClose : backToLink} closeLabel={t("common.close")} width="md">
      <div ref={sectionBody} className="h-full">
        <WhatsAppHeldFiles onBack={backToLink} onCountChange={setListCount} />
      </div>
    </SettingsSurface>;
  }
  const heldRow = status && <HeldFilesRow count={status.held_count} buttonRef={heldButton} onOpen={() => { setListCount(status.held_count); setListOpen(true); }} />;
  const cancel = <button type="button" className={secondaryButtonClass} onClick={() => { setIssued(null); setProblem(null); }}>{t(key("cancel"))}</button>;
  const create = (label: string) => <button type="button" disabled={busy || !status?.disclosure || !status.disclosure_token} className={primaryButtonClass} onClick={createCode}>{t(key(label))}</button>;
  const blocked = problem === "setup_required" || status?.receiving_businesses.length === 0;
  const readingNotice = t(key("reading_notice"));
  let body: ReactNode;
  let footer: ReactNode;
  if (status?.linked) {
    body = <WhatsAppLinkedDetails status={status} heldRow={heldRow} />;
    footer = <>
      {!confirmUnlink && <p className={`${muted} flex-1`}>{readingNotice}</p>}
      <button type="button" className="min-h-11 shrink-0 rounded-full border border-[#7d8a84]/60 bg-white px-5 font-medium text-[#172b26] hover:bg-[#F7F5EE] dark:border-white/20 dark:bg-[#1f2225] dark:text-white dark:hover:bg-white/10" onClick={() => setConfirmUnlink(true)}>{t(key("unlink"))}</button>
    </>;
  } else if (issued && !issued.expired) {
    body = <Waiting code={issued.code} seconds={issued.seconds} />;
    footer = <>{issued.code.wa_me_url && <><p className={`${muted} min-w-0 flex-1 max-tablet:hidden`}>{t(key("desktop_prompt"))}</p>
      <OpenWhatsApp url={issued.code.wa_me_url} /></>}{cancel}</>;
  } else if (issued) {
    body = <>
      <div className={box} role="status"><Clock className="shrink-0" size={20} aria-hidden="true" /><div><h3 className={title}>{t(key("expired_title"))}</h3><p className={muted}>{t(key("expired_body"))}</p></div></div>
      <div className="flex items-center gap-6"><QR code={issued.code} expired /><div className="min-w-0 flex-1 space-y-3"><p className={muted}>{t(key("expired_message"))}</p><CodeMessage code={issued.code} expired />
        <div className="hidden tablet:block">{create("new_code")}</div>
      </div></div>
    </>;
    footer = <><div className="grid tablet:hidden">{create("new_code")}</div>{cancel}</>;
  } else if (problem === "rate_limited") {
    footer = <>{create("new_code")}{cancel}</>;
  } else if (blocked) {
    body = <Intro blocked />;
    footer = <a href="/biz?view=business&tab=datos" className={primaryButtonClass} onClick={(event) => {
      if (!business) return;
      event.preventDefault();
      frame.onClose();
      business.openPanel({ kind: "business", tab: "datos", focus: "rnc" });
    }}>{t("business.switcher.settings")}</a>;
  } else if (status && problem !== "unavailable") {
    body = <Intro blocked={false} disclosure={status.disclosure} />;
    footer = create("link_phone");
  } else if (!problem) {
    body = <p role="status">{t(key("loading"))}</p>;
  }
  return <SettingsSurface {...frame} title={t(key("title"))} closeLabel={t("common.close")} width="md"
    footer={footer && <div className={`flex flex-col gap-3 tablet:flex-row tablet:items-center tablet:justify-end ${inWindow && status?.linked ? "max-tablet:-mx-1 max-tablet:pb-3" : ""}`}>{footer}</div>}>
    <div ref={sectionBody} tabIndex={-1} className={`space-y-[21px] px-4 py-5 text-base text-[#172b26] dark:text-white ${status?.linked ? "max-tablet:pb-4 tablet:px-5 tablet:pt-4" : "tablet:px-6"}`}>
      {!confirmUnlink && problem && problem !== "setup_required" && <p role="alert" className={inlineFailureTextClass}>{t(key(`problem_${problem}`))}</p>}
      {status && !status.linked && heldRow}
      {body}
      {status?.linked && confirmUnlink && <ConfirmDialog isOpen detailed tone="primary"
        title={t(key("unlink_title"), { last4: status.last4 })}
        description={<div className="space-y-4">
          {status.held_count === 0 ? <p>{t(key("unlink_empty"))}</p> : (
            <ul className="space-y-2.5">
              {["unlink_stop", "unlink_held", "unlink_reading", "unlink_no_message"].map(name => (
                <li key={name} className="flex gap-2.5 before:mt-[9px] before:size-1.5 before:shrink-0 before:rounded-full before:bg-[#7d8a84] dark:before:bg-white/50">
                  {t(key(name), { count: status.held_count })}
                </li>
              ))}
            </ul>
          )}
          <p className={muted}>{readingNotice}</p>
        </div>}
        confirmLabel={t("workspace_setup_preview.unlink")} cancelLabel={t(key("cancel"))}
        isBusy={busy} error={problem && t(key(`problem_${problem}`))}
        onCancel={() => { if (!busy) { setConfirmUnlink(false); setProblem(null); } }}
        onConfirm={unlink}
      />}
    </div>
  </SettingsSurface>;
}
