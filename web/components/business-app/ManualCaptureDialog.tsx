"use client";

import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import AdaptivePanel from "@/components/ui/AdaptivePanel";
import { businessTypedNotesAvailable, type BusinessCaptureInput } from "@/lib/business-api";
import type { BusinessDossier } from "@/lib/business-dossier";
import { recordGone } from "@/lib/failure-screen";
import { randomId } from "@/lib/random-id";
import { getChosenGrant } from "@/lib/business-grant";
import { useBusiness } from "./BusinessWorkspace";
import { primaryButtonClass, secondaryButtonClass } from "./business-ui";
import NoteCount, { NOTE_LIMIT, noteLength, withinNoteLimit } from "./NoteCount";

export function validCaptureText(text: string): boolean {
  return Boolean(text.trim()) && noteLength(text) <= NOTE_LIMIT && !text.includes("\0");
}

export function captureOutcomeUnknown(status: number | undefined, code: string | undefined): boolean {
  return status === 409 && (code === "business_action_unsettled" || code === "outcome_unknown");
}

type Phase = "idle" | "saving" | "uncertain" | "refused";

export default function ManualCaptureDialog({ isOpen, target, revision, onClose, onSaved, onPending, onRetained, onGone, onUnavailable }: {
  isOpen: boolean;
  target?: BusinessCaptureInput["draft"];
  /** The facts revision the note is added to, as the record's history lists it; `target.version` is what the API checks. */
  revision?: number;
  onClose: () => void;
  onSaved: (dossier: BusinessDossier) => void;
  onPending?: (pending: boolean) => void;
  onRetained?: (retained: boolean) => void;
  onGone?: () => void;
  onUnavailable?: () => void;
}) {
  const { t } = useTranslation();
  const textId = useId();
  const { source, records } = useBusiness();
  const [text, setText] = useState("");
  const [accessDenied, setAccessDenied] = useState(false);
  const [phase, setPhase] = useState<Phase>("idle");
  const [submittedTarget, setSubmittedTarget] = useState<BusinessCaptureInput["draft"]>();
  const [problem, setProblem] = useState<string | null>(null);
  // The request is fixed at the first save, its Business included, so a retry repeats it whatever is chosen by then.
  const command = useRef<{ input: BusinessCaptureInput; key: string; grant: string | null } | null>(null);
  const inFlight = useRef(false);
  const active = useRef(true);
  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);
  const available = businessTypedNotesAvailable(records.workspace);
  // The server can turn typed notes off while the note is open; a hidden dialog must not stay open and hold the record busy.
  useEffect(() => { if (isOpen && !available && phase !== "saving") onClose(); }, [isOpen, available, phase, onClose]);

  const save = async () => {
    if (inFlight.current || phase === "refused" || !validCaptureText(text)) return;
    command.current ??= { input: { text, ...(target ? { draft: { ...target } } : {}) }, key: randomId(), grant: getChosenGrant() };
    const submitted = command.current;
    setSubmittedTarget(submitted.input.draft);
    inFlight.current = true;
    setPhase("saving");
    setProblem(null);
    onPending?.(true);
    try {
      const saved = await source.captureNote(submitted.input, submitted.key, submitted.grant);
      if (!active.current) return;
      command.current = null;
      setSubmittedTarget(undefined);
      setText("");
      onRetained?.(false);
      setPhase("idle");
      onPending?.(false);
      onSaved(saved);
    } catch (error) {
      if (!active.current) return;
      if (submitted.input.draft && onGone && recordGone(error)) {
        onPending?.(false);
        onGone();
        return;
      }
      const { status, code } = error as { status?: number; code?: string };
      if (status && status >= 400 && status < 500 && !captureOutcomeUnknown(status, code)) {
        setPhase("refused");
        onPending?.(false);
        const unavailable = status === 401 || status === 403 || status === 404 || code === "permission_denied";
        setProblem(unavailable ? t("business.capture.unavailable", "Your current access does not allow saving this note. Your text is retained.") : code === "stale_version" ? t("business.capture.stale", "This record changed. Close this note, check the current revision, then reopen it. Your text is retained.") : t("business.capture.refused", "The note could not be saved. Your text is retained; review the request before trying again."));
        setAccessDenied(unavailable);
        if (unavailable) onUnavailable?.();
      } else {
        setPhase("uncertain");
        setProblem(t("business.capture.uncertain", "We could not confirm whether the note was saved. Your original request is retained. Retry only this same request to check its outcome."));
      }
    } finally { inFlight.current = false; }
  };

  if (!available || !isOpen) return null;
  const saving = phase === "saving";
  const displayedTarget = submittedTarget ?? target;
  return <AdaptivePanel title={t(target ? "business.capture.append" : "business.capture.write", target ? "Add a note to this record" : "Save a note")} closeLabel={t("common.close", "Close")} onClose={() => { if (!saving) onClose(); }} width="md">
    <form onSubmit={(event) => { event.preventDefault(); void save(); }} className="space-y-4 p-5">
      <p className="text-[14px] leading-relaxed text-black/65 dark:text-white/65">{t("business.capture.help", "Save your original words for review. This creates no assistant reply and records no money movement.")}</p>
      {displayedTarget && revision !== undefined ? <p className="text-[13px] text-black/60 dark:text-white/60">{t("business.capture.target_revision", "Record revision {{version}}", { version: revision })}</p> : null}
      <label htmlFor={textId} className="block text-[13px] font-medium text-black/65 dark:text-white/65">{t("business.capture.text", "Original note")}</label><textarea id={textId} value={text} aria-describedby={`${textId}-count`} onChange={(event) => { const next = withinNoteLimit(event.target.value); setText(next); onRetained?.(next.length > 0); }} readOnly={phase !== "idle"} required autoFocus rows={7} className="mt-2 block w-full rounded-item border border-black/15 bg-transparent p-3 text-[16px] font-normal leading-relaxed text-black outline-none focus-visible:ring-2 focus-visible:ring-black/20 dark:border-white/20 dark:text-white" /><NoteCount id={`${textId}-count`} count={noteLength(text)} />
      {problem ? <p role="alert" className="text-[14px] leading-relaxed text-black/75 dark:text-white/75">{problem}</p> : null}
      <div className="flex flex-wrap gap-3">
        <button type="button" disabled={saving} className={secondaryButtonClass} onClick={onClose}>{t("common.close", "Close")}</button>
        {phase === "refused" && !accessDenied ? <button type="button" className={secondaryButtonClass} onClick={() => { command.current = null; setSubmittedTarget(undefined); setPhase("idle"); setProblem(null); }}>{t("business.capture.edit_request", "Edit request")}</button> : null}
        <button type="submit" disabled={saving || phase === "refused" || !validCaptureText(text)} className={primaryButtonClass}>{t(saving ? "business.capture.saving" : phase === "uncertain" ? "business.capture.retry" : "business.capture.save", saving ? "Saving…" : phase === "uncertain" ? "Retry the same note" : "Save note")}</button>
      </div>
    </form>
  </AdaptivePanel>;
}
