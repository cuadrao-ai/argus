"use client";

import { type FormEvent, useEffect, useId, useRef, useState } from "react";
import { AlertCircle } from "lucide-react";
import { useTranslation } from "react-i18next";
import businessName from "@cuadrao/shared/business-name.json";
import filerTaxIdLength from "@cuadrao/shared/filer-tax-id.json";
import { wholeTaxId, type FiscalProfile, type FiscalProfileInput, type FiscalProfileSaved, type LegalNameInput, type TaxIdType } from "@/lib/business-dgii";
import { randomId } from "@/lib/random-id";
import { referenceCode } from "@/lib/failure-screen";
import { ReferenceCode } from "@/components/status/ReferenceCode";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import CenteredDialog from "@/components/ui/CenteredDialog";
import { FormField } from "@/components/ui/FormField";
import { formatBusinessName } from "./business-format";
import { primaryButtonClass, quietButtonClass, secondaryButtonClass } from "./business-ui";
import DgiiRegistryStatus, { registryStatusOf, useRegistryLookup, type RegistryLookup, type RegistryStatusState } from "./DgiiRegistryStatus";

/** A refusal the server explains; retrying the same values cannot help. */
type Problem = { field?: "number"; text: string; retry: boolean; reference?: string };
/** `stored` is true when the name shown is the one confirmed for this number; only an unstored match asks to confirm. */
type LegalNameState = Exclude<RegistryStatusState, { status: "inactive" }> | { status: "inactive"; name: string; registryStatus: string; stored: boolean };
/** What the sheet saved: the profile, and how many drafts the server moved to Ventas with it. */
export type TaxIdSaved = { profile: FiscalProfile; retyped: number };

/** The tag is always the registry's current word for the typed number. A name confirmed for that
 * number is shown in place of the registry's, and is Verificado only while the registry says verificado. */
function legalNameState(profile: FiscalProfile, digits: string, lookup: RegistryLookup): LegalNameState {
  const stored = profile.legal_name && profile.tax_id?.value === digits ? profile.legal_name.value : null;
  const registry = registryStatusOf(lookup);
  if (registry.status === "checking") return registry;
  if (registry.status === "failed" || registry.status === "unverified") return { ...registry, name: stored };
  if (registry.status === "inactive") return { ...registry, name: stored ?? registry.name, stored: stored !== null };
  return stored ? { status: "verified", name: stored } : { status: "pending", name: registry.name };
}

/**
 * The RNC's own step: one field for the RNC or the cédula. The server names which of the two a number is,
 * and the registry answers with the Razón social. Saving is the confirmation: the number first, then that name.
 */
export default function BusinessFiscalProfile({ profile, save, saveLegalName, onSaved, onHeldElsewhere, onClose, onDirtyChange }: {
  profile: FiscalProfile;
  save: (input: FiscalProfileInput, key: string) => Promise<FiscalProfileSaved>;
  /** Absent where there is no registry: the sample and the local preview. */
  saveLegalName?: (input: LegalNameInput, key: string) => Promise<FiscalProfile>;
  onSaved: (saved: TaxIdSaved) => void;
  /** The number belongs to another Business this person can open. */
  onHeldElsewhere: (grant: string) => void;
  onClose: () => void;
  onDirtyChange?: (dirty: boolean) => void;
}) {
  const { t, i18n } = useTranslation();
  const base = useId();
  // The sheet a phone gets pads its own body. The dialog does not.
  const { isBelowDesktop } = useResponsiveLayout();
  const field = useRef<HTMLInputElement>(null);
  const [value, setValue] = useState(profile.tax_id?.value ?? "");
  // The name this save writes: the saved one, or the Razón social the person chose to use.
  const [name, setName] = useState<string | null>(null);
  const [left, setLeft] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<Problem | null>(null);
  // One key per number being confirmed, so a retry after a failed second step replays instead of writing twice.
  const confirmKey = useRef<{ key: string; id: string } | null>(null);
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  const typed = value.trim();
  const digits = typed.replace(/\D/g, "");
  const whole = wholeTaxId(typed) !== null;
  // The registry is asked only about a whole number. It refuses what is not a tax id, in the server's words.
  const { lookup, retry: retryLookup } = useRegistryLookup(saveLegalName && whole ? { value: typed } : null);
  const refusal = lookup?.status === "failed" && lookup.code && i18n.exists(`business.dgii.error.${lookup.code}`) ? t(`business.dgii.error.${lookup.code}`) : null;
  const answered = lookup?.status === "done" ? lookup.answer.tax_id : null;
  const stored = profile.tax_id && profile.tax_id.value === digits ? profile.tax_id : null;
  const kind: TaxIdType | null = answered?.type ?? stored?.type ?? null;
  const legal = lookup && !refusal ? legalNameState(profile, answered?.value ?? digits, lookup) : null;
  const confirming = legal?.status === "pending" || (legal?.status === "inactive" && !legal.stored);
  const savedName = profile.name ?? "";
  const nextName = name ?? savedName;
  const unchanged = nextName === savedName && (typed ? digits : "") === (profile.tax_id?.value ?? "");
  useEffect(() => { onDirtyChange?.(!unchanged); }, [unchanged, onDirtyChange]);
  useEffect(() => () => onDirtyChange?.(false), [onDirtyChange]);
  const legalName = legal && "name" in legal ? legal.name : null;
  const offered = legalName ? legalName.slice(0, businessName.max_length) : null;
  const shownName = formatBusinessName(nextName, t("business.overview.title", "My business"));
  const lengthError = left && typed && !whole ? t("business.dgii.error.tax_id_length") : null;
  const numberError = problem?.field === "number" ? problem.text : refusal ?? lengthError;
  const hint = t(digits.length > filerTaxIdLength.rnc ? "business.dgii.tax_id_hint_cedula" : "business.dgii.tax_id_hint_rnc");

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy || !nextName.trim() || (unchanged && !confirming)) return;
    if (typed && (!whole || refusal)) { setLeft(true); field.current?.focus(); return; }
    setBusy(true);
    setProblem(null);
    const confirmed = confirming && legal && answered ? { name: legal.name, taxId: answered } : null;
    if (confirmed && confirmKey.current?.id !== digits) confirmKey.current = { key: randomId(), id: digits };
    try {
      let next: FiscalProfile = profile;
      let retyped = 0;
      if (!unchanged) {
        const answer = await save({ name: nextName.trim(), previous_name: profile.name, tax_id: typed ? { value: typed } : null, previous_tax_id: profile.tax_id }, randomId());
        next = answer;
        retyped = answer.retyped_drafts ?? 0;
      }
      if (confirmed && saveLegalName && confirmKey.current) {
        next = await saveLegalName({ legal_name: confirmed.name, previous_legal_name: next.legal_name?.value ?? null, tax_id: confirmed.taxId, confirmed: true }, confirmKey.current.key);
        confirmKey.current = null;
      }
      onSaved({ profile: next, retyped });
    } catch (error) {
      if (!mounted.current) return;
      const { code, context, status } = error as { code?: string; context?: { existing_grant_id?: unknown }; status?: number };
      if (code === "business_rnc_registered") {
        const grant = context?.existing_grant_id;
        if (typeof grant === "string" && grant) onHeldElsewhere(grant);
        else setProblem({ field: "number", text: t("business.dgii.error.business_rnc_registered"), retry: false });
        return;
      }
      if (status === 429) { setProblem({ text: t("auth.errors.too_many_requests"), retry: false }); return; }
      const known = Boolean(code) && i18n.exists(`business.dgii.error.${code}`);
      if (known && code?.startsWith("tax_id_")) setProblem({ field: "number", text: t(`business.dgii.error.${code}`), retry: false });
      else setProblem({ text: known ? t(`business.dgii.error.${code}`) : t("business.dgii.profile_failed"), retry: !known, reference: known ? undefined : referenceCode(error) });
    } finally {
      if (mounted.current) setBusy(false);
    }
  };

  const formId = `${base}-form`;
  const title = <span className="block">{t("business.settings.profile_identity_title")}<span className="mt-1 block font-sans text-[14px] font-normal leading-[21px] text-[#56635e] dark:text-white/70">{t("workspace_setup_preview.for_business")} <strong data-testid="tax-id-sheet-business" className="font-semibold text-[#172b26] dark:text-white">{shownName}</strong></span></span>;
  const footer = <div className="flex flex-wrap items-center justify-end gap-3">
    <button type="button" className={secondaryButtonClass} disabled={busy} onClick={onClose}>{t("common.cancel")}</button>
    <button type="submit" form={formId} className={primaryButtonClass} aria-busy={busy || undefined} disabled={busy || (unchanged && !confirming)}>{t("business.settings.profile_save_changes")}</button>
  </div>;
  return (
    <CenteredDialog title={title} closeLabel={t("common.close")} onClose={onClose} dismissible={!busy} initialFocusRef={field} footer={footer} testId="business-tax-id-sheet">
      <form id={formId} noValidate onSubmit={(event) => void submit(event)} className={`space-y-4 pb-5 pt-3 ${isBelowDesktop ? "" : "px-6"}`} data-testid="business-fiscal-profile">
        <FormField
          ref={field}
          id={`${base}-number`}
          name="tax-id-value"
          label={<>{t("business.dgii.tax_id_label")}<span className="ml-1 text-[14px] font-normal text-[#56635e] dark:text-white/70">({t("workspace_setup_preview.optional")})</span></>}
          placeholder={t("business.dgii.tax_id_example_rnc")}
          hint={hint}
          reserveMessages={[hint, t("business.dgii.error.tax_id_length")]}
          error={numberError}
          alertOnError={problem?.field === "number"}
          inputSuffix={kind ? t(`business.dgii.tax_id_${kind}`) : undefined}
          inputMode="numeric"
          autoComplete="off"
          spellCheck={false}
          maxLength={13}
          value={value}
          disabled={busy}
          onBlur={() => setLeft(true)}
          onChange={(event) => { setValue(event.target.value); setLeft(false); setProblem(null); }}
        />
        {legal ? <DgiiRegistryStatus state={legal} onRetry={retryLookup} testId="legal-name" label={t("business.dgii.legal_name.label")} /> : null}
        {offered && offered !== nextName.trim() ? (
          <button type="button" data-testid="use-legal-name" disabled={busy} className={`${quietButtonClass} -ml-1`} onClick={() => setName(offered)}>
            {t("business.settings.profile_use_legal_name_placeholder", { name: offered })}
          </button>
        ) : null}
        {confirming && kind ? <p data-testid="legal-name-confirm" className="[overflow-wrap:anywhere] text-[14px] leading-relaxed text-[#56635e] dark:text-white/70">{t(`business.dgii.legal_name.confirm_on_save_${kind}`, { business: shownName })}</p> : null}
        {problem && !problem.field ? (
          <div role="alert" className="flex items-start gap-2 text-[14px] leading-relaxed text-[#9e2f39] dark:text-[#ec9aa0]">
            <AlertCircle className="mt-[3px] h-4 w-4 shrink-0" aria-hidden="true" />
            <div className="min-w-0">
              <p>{problem.text}{problem.reference ? <> <ReferenceCode reference={problem.reference} /></> : null}</p>
              {problem.retry ? <button type="submit" disabled={busy} className={`${quietButtonClass} -ml-1`}>{t("common.retry", "Retry")}</button> : null}
            </div>
          </div>
        ) : null}
      </form>
    </CenteredDialog>
  );
}
