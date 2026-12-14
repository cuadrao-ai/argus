"use client";

import { BUSINESS_SETTING_ROWS, profileTaxIdLabelKey } from "@/components/business-app/business-settings-navigation";
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import businessName from "@cuadrao/shared/business-name.json";
import { useBusiness } from "@/components/business-app/BusinessWorkspace";
import { useBusinessCache } from "@/components/business-app/read-cache-context";
import BusinessFiscalProfile, { type TaxIdSaved } from "@/components/business-app/BusinessFiscalProfile";
import DgiiRegistryTag from "@/components/business-app/DgiiRegistryTag";
import { DossierRow, DossierRows, type RowEdit } from "@/components/business-app/dossier/DossierParts";
import { SettingsReadOnly } from "@/components/business-app/foundation/SettingsLayout";
import { SURFACE_CARD } from "@/components/business-app/foundation/surfaces";
import IdentityEditor from "@/components/identity/IdentityEditor";
import { useIdentityAppearance } from "@/components/identity/IdentityMark";
import { saveAppearance, IDENTITY_EVENT, DEFAULT_APPEARANCE } from "@/lib/identity-appearance";
import { BusinessMark } from "@/components/business-app/BusinessSwitcher";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import BottomSheet from "@/components/ui/BottomSheet";
import CenteredDialog from "@/components/ui/CenteredDialog";
import { invitationStorageKeys } from "./businessAccessPreviewState";
import { readBusinessProfilePreview, saveBusinessProfilePreview, saveBusinessProvidedDetails, seedProfilePreview } from "./businessProfilePreviewState";
import { canManageBusiness, quietButtonClass } from "@/components/business-app/business-ui";
import { formatBusinessName } from "@/components/business-app/business-format";
import BusinessProfileDetails, { type DetailsSaver, type OpenRow } from "./BusinessProfileDetails";
import { useBusinessProfile } from "@/components/business-app/useBusinessProfile";
import { businessAppearanceState, businessSettingsRequest, checkBusinessDetails, subscribeBusinessAppearance } from "@/lib/business-profile-api";
import { showToast } from "@/components/business-app/foundation/toasts";
import type { FiscalProfile, FiscalProfileInput, FiscalProfileSaved } from "@/lib/business-dgii";
import { randomId } from "@/lib/random-id";
import { isolatedSettingRows } from "@/components/business-app/useVisibleBusinessSettings";
import { referenceCode } from "@/lib/failure-screen";
import { ReferenceCode } from "@/components/status/ReferenceCode";

const changedEvent = "workspace-preview-profile-changed";
const emptyStorage = { getItem: () => null, setItem: () => {} };
// eslint-disable-next-line no-restricted-syntax -- The development-only profile reuses the business-scoped guide store.
const storage = () => typeof window === "undefined" ? emptyStorage : window.localStorage;
const FISCAL = ["fiscal-profile"];

/** Perfil: who the Business is, where it is and how it presents itself, one fact to a row. `flashTaxId` washes the RNC row when another screen sends the person to it. */
export default function BusinessProfilePreview({ flashTaxId, onDirtyChange }: { flashTaxId?: number; onDirtyChange?: (dirty: boolean) => void }) {
  const { chosen } = useBusiness();
  return <BusinessProfileContent key={chosen?.space_id ?? ""} flashTaxId={flashTaxId} onDirtyChange={onDirtyChange} />;
}

const noDirty = () => {};

function BusinessProfileContent({ flashTaxId, onDirtyChange = noDirty }: { flashTaxId?: number; onDirtyChange?: (dirty: boolean) => void }) {
  const workspace = useBusiness();
  const { chosen, records, renamePreviewBusiness, reload: reloadWorkspace, chooseBusiness, openPanel } = workspace;
  const { t } = useTranslation();
  const { isBelowDesktop } = useResponsiveLayout();
  const businessId = chosen?.space_id ?? "";
  const live = workspace.source.mode === "live";
  const server = useBusinessProfile(businessId, live && Boolean(businessId), reloadWorkspace);
  const refuseProfile = server.refuse;
  const cache = useBusinessCache(businessSettingsRequest);
  const [fiscal, setFiscal] = useState<FiscalProfile | null>(() => live && businessId ? cache.kept<FiscalProfile>(FISCAL) ?? null : null);
  const [fiscalFailed, setFiscalFailed] = useState(false);
  const [fiscalReference, setFiscalReference] = useState<string | null>(null);
  const fiscalRequest = useRef<AbortController | null>(null);
  const fiscalRefused = useRef(false);
  const fetchFiscal = useCallback(async () => {
    fiscalRequest.current?.abort();
    const controller = new AbortController(); fiscalRequest.current = controller;
    const keep = cache.begin<FiscalProfile>(FISCAL);
    try {
      const value = await businessSettingsRequest<FiscalProfile>("/business/fiscal-profile", { signal: controller.signal });
      if (controller.signal.aborted) return;
      if (!fiscalRefused.current) { keep(value); setFiscal(value); setFiscalFailed(false); }
    } catch (error) {
      if (controller.signal.aborted) return;
      setFiscalFailed(true); setFiscalReference(referenceCode(error));
      if (refuseProfile(error)) { fiscalRefused.current = true; cache.forget(FISCAL); setFiscal(null); }
    }
  }, [refuseProfile, cache]);
  useEffect(() => {
    if (!live || !businessId || server.refused) return;
    void fetchFiscal();
    return () => fiscalRequest.current?.abort();
  }, [live, businessId, server.refused, fetchFiscal]);
  useEffect(() => {
    if (!server.refused) return;
    fiscalRefused.current = true; fiscalRequest.current?.abort(); setFiscal(null);
  }, [server.refused]);

  // The sample has no server: its profile lives in the browser's guide store.
  const refresh = useCallback(() => window.dispatchEvent(new Event(changedEvent)), []);
  const subscribe = useCallback((listener: () => void) => {
    window.addEventListener("storage", listener); window.addEventListener(changedEvent, listener);
    return () => { window.removeEventListener("storage", listener); window.removeEventListener(changedEvent, listener); };
  }, []);
  useEffect(() => { if (!live && seedProfilePreview(storage(), businessId)) refresh(); }, [live, businessId, refresh]);
  const snapshot = useCallback(() => live ? "" : storage().getItem(invitationStorageKeys(businessId).guide) ?? "", [businessId, live]);
  const raw = useSyncExternalStore(subscribe, snapshot, () => "");
  const sampleName = chosen?.name ?? "";
  const sampleCountry = records.workspace?.country;
  const sample = useMemo(() => { void raw; return live ? null : readBusinessProfilePreview(storage(), businessId, sampleName, sampleCountry); }, [raw, businessId, sampleName, sampleCountry, live]);

  const manages = canManageBusiness(chosen) && !(live && server.refused);
  // One fiscal profile feeds the name row, the RNC row and the RNC's own step, so two saves in a row send the fresh pair.
  const profile: FiscalProfile | null = live ? fiscal : sample ? { name: sample.name, tax_id: sample.taxId, legal_name: null, can_edit: manages } : null;
  const canEdit = Boolean(profile?.can_edit) && manages;
  const details = live ? server.profile?.details : sample?.providedDetails;
  const country = live ? server.profile?.country : sample?.country;

  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  // Every write from Perfil takes a turn: details, name, RNC, Razón social and image. A write reads the revision when its
  // turn comes, so no two name one revision. A row or the RNC step asked for meanwhile waits in `asked` and opens when the
  // last write lands. A write that fails keeps its own row open, and the wait is dropped.
  const turn = useRef<Promise<unknown>>(Promise.resolve());
  const writing = useRef(0);
  const asked = useRef<(() => void) | null>(null);
  const [busy, setBusy] = useState(false);
  const alone = useCallback(<T,>(write: () => Promise<T>): Promise<T> => {
    writing.current += 1; setBusy(true);
    const mine = turn.current.then(write);
    turn.current = mine.then(() => true, () => false).then(landed => {
      writing.current -= 1;
      if (writing.current) return;
      const open = asked.current; asked.current = null;
      if (mounted.current) { setBusy(false); if (landed) open?.(); }
    });
    return mine;
  }, []);
  // A fiscal write drops the read that was on its way: an answer asked before the write never replaces what it saved.
  const fiscalWrite = useCallback(async <T extends FiscalProfile>(write: () => Promise<T>): Promise<T> => {
    fiscalRequest.current?.abort();
    const next = await write();
    cache.put(FISCAL, next); setFiscal(next);
    return next;
  }, [cache]);
  const saveFiscal = useCallback((input: FiscalProfileInput, key: string): Promise<FiscalProfileSaved> => alone(async () => {
    if (!live) {
      const taxId = saveBusinessProfilePreview(storage(), businessId, input);
      renamePreviewBusiness?.(input.name);
      refresh();
      return { name: input.name, tax_id: taxId, legal_name: null, can_edit: true, retyped_drafts: 0 };
    }
    let next: FiscalProfileSaved;
    try { next = await fiscalWrite(() => businessSettingsRequest<FiscalProfileSaved>("/business/fiscal-profile", { method: "PATCH", headers: { "Idempotency-Key": key }, body: JSON.stringify(input) })); }
    catch (error) {
      // A save the server refuses for lost access takes the facts off the screen, as a refused read does.
      if (refuseProfile(error)) { fiscalRefused.current = true; cache.forget(FISCAL); setFiscal(null); }
      throw error;
    }
    // The switcher and the setup guide read the Business again; this screen keeps the server's answer.
    reloadWorkspace();
    // A fiscal save can move the profile's revision, which counts the name. The rows read it again before their next save.
    await server.refresh();
    return next;
  }), [alone, live, businessId, renamePreviewBusiness, refresh, reloadWorkspace, cache, refuseProfile, server, fiscalWrite]);
  const { saveLegalName: sourceLegalName } = workspace.source;
  const saveLegalName = useMemo(() => live && sourceLegalName ? (input: Parameters<typeof sourceLegalName>[0], key: string) => alone(() => fiscalWrite(() => sourceLegalName(input, key))) : undefined, [live, sourceLegalName, fiscalWrite, alone]);
  const saveDetails: DetailsSaver = useCallback(changed => alone(async () => {
    if (live) return (await server.save({ details: changed })).details;
    const saved = saveBusinessProvidedDetails(storage(), businessId, { ...readBusinessProfilePreview(storage(), businessId, "", null).providedDetails, ...changed });
    refresh();
    return saved;
  }), [alone, live, server, businessId, refresh]);

  // One row is open at a time. Opening another closes it, and an open row with unsaved text is what the page guards.
  const [openKey, setOpenKey] = useState<string | null>(null);
  const [sheet, setSheet] = useState(false);
  const [image, setImage] = useState(false);
  const row: OpenRow = useMemo(() => {
    const open = (key: string) => { onDirtyChange(false); setOpenKey(key); };
    return { key: openKey, busy, onDirtyChange,
      open: key => { if (writing.current) asked.current = () => open(key); else open(key); },
      // Only its own row: a save that lands after another row opened leaves that row alone.
      close: key => setOpenKey(current => current === key ? null : current) };
  }, [openKey, busy, onDirtyChange]);
  useEffect(() => () => onDirtyChange(false), [onDirtyChange]);
  // Lost access leaves nothing open and nothing to discard.
  useEffect(() => { if (server.refused) { setOpenKey(null); setSheet(false); setImage(false); onDirtyChange(false); } }, [server.refused, onDirtyChange]);
  const imageOpener = useRef<HTMLButtonElement>(null);
  const appearance = useIdentityAppearance(`business:${businessId}`) ?? DEFAULT_APPEARANCE;
  const appearanceState = useSyncExternalStore(subscribeBusinessAppearance, () => businessAppearanceState(businessId), () => null);
  const imagePending = live && server.profile?.appearance.kind === "image" && appearanceState !== "ready";

  // The name row writes through the fiscal profile, as the RNC does.
  const [nameDraft, setNameDraft] = useState("");
  const [nameSaving, setNameSaving] = useState(false);
  const [nameFailed, setNameFailed] = useState(false);
  const nameOpen = openKey === "name";
  const savedName = profile?.name ?? "";
  const nameDirty = nameOpen && nameDraft.trim() !== savedName;
  useEffect(() => { if (nameOpen) onDirtyChange(nameDirty); }, [nameOpen, nameDirty, onDirtyChange]);
  const closeName = () => { onDirtyChange(false); row.close("name"); };
  const saveName = async () => {
    if (!profile || writing.current || !nameDraft.trim()) return;
    if (!nameDirty) { closeName(); return; }
    setNameSaving(true); setNameFailed(false);
    try {
      await saveFiscal({ name: nameDraft.trim(), previous_name: profile.name, tax_id: profile.tax_id, previous_tax_id: profile.tax_id }, randomId());
      if (mounted.current) closeName();
    } catch { if (mounted.current) setNameFailed(true); }
    finally { if (mounted.current) setNameSaving(false); }
  };

  const failureReference = server.reference ?? fiscalReference;
  if (live && (server.refused || !server.profile || !fiscal)) return <div className={SURFACE_CARD} data-testid="business-profile-preview">{server.failed || fiscalFailed ? <><p role="alert">{t(server.refused ? "business.lifecycle.errors.business_unavailable" : "business.empty.overview_error")} {failureReference ? <ReferenceCode reference={failureReference} /> : null}</p>{!server.refused ? <button type="button" className={quietButtonClass} onClick={() => { server.retry(); setFiscalFailed(false); void fetchFiscal(); }}>{t("common.retry")}</button> : null}</> : <div aria-busy="true" className="h-40 animate-pulse rounded-item bg-black/5 dark:bg-white/10" />}</div>;
  if (!profile || !details) return null;

  const title = formatBusinessName(profile.name, t("business.overview.title", "My business"));
  const taxId = profile.tax_id;
  const legalName = profile.legal_name?.value ?? null;
  const countryLabel = country ? t(`workspace_setup_preview.country_${country.toLowerCase()}`, { defaultValue: country }) : "";
  const pending = t("business.settings.profile_pending");
  const nameNeeded = nameOpen && !nameDraft.trim();
  const nameEdit: RowEdit | undefined = canEdit ? {
    open: nameOpen, saving: nameSaving, locked: false, disabled: nameNeeded || busy,
    onOpen: () => { setNameDraft(savedName); setNameFailed(false); row.open("name"); },
    onSave: () => void saveName(),
    onCancel: () => { setNameFailed(false); closeName(); },
    editor: <label><input name="business-name" aria-label={t(BUSINESS_SETTING_ROWS.name.label)} aria-invalid={nameNeeded || undefined} autoComplete="organization" placeholder={t("workspace_setup_preview.business_name_example")} maxLength={businessName.max_length} value={nameDraft} disabled={nameSaving} onChange={event => { setNameDraft(event.target.value); setNameFailed(false); }} /></label>,
  } : undefined;
  const nameBelow = !nameOpen ? null : nameNeeded ? <p>{t("business.settings.profile_name_needed_placeholder")}</p> : nameFailed ? <p role="alert" className="text-[#9e2f39] dark:text-[#ec9aa0]">{t("business.settings.profile_details_failed")} <button type="button" className="font-medium underline underline-offset-4" onClick={() => void saveName()}>{t("common.retry")}</button></p> : null;
  const taxIdLabel = t(profileTaxIdLabelKey(taxId?.type));
  const showSheet = () => { onDirtyChange(false); setOpenKey(null); setSheet(true); };
  const openSheet = () => { if (writing.current) asked.current = showSheet; else showSheet(); };
  const sheetSaved = ({ retyped }: TaxIdSaved) => {
    setSheet(false); onDirtyChange(false);
    showToast({ kind: "success", text: [t("business.settings.profile_details_saved"), retyped > 0 ? t("business.settings.profile_drafts_retyped", { count: retyped }) : ""].filter(Boolean).join(" ") });
  };
  const group = (key: string, titleKey: string, rows: ReactNode) => <section aria-labelledby={`profile-group-${key}`} className="mt-[34px]">
    <h3 id={`profile-group-${key}`} className="mb-2 flex min-h-7 items-center text-[14px] font-medium leading-5 text-[#56635e] dark:text-white/70">{t(titleKey)}</h3>
    <DossierRows look="settings">{rows}</DossierRows>
  </section>;
  const detailRows = (which: "contact" | "presence") => <BusinessProfileDetails group={which} saved={details} canEdit={manages} row={row} onSave={saveDetails} onCheck={live ? checkBusinessDetails : undefined} country={live ? country ?? undefined : undefined} location={live ? server.profile?.location_directory : undefined} />;
  const imageEditor = <div className="pb-5 pt-1 desktop:px-6">
    <IdentityEditor saved={appearance} name={title} business pictureTransport={server.profile?.picture_transport} onSave={async next => { if (live) return alone(() => server.saveAppearance(next)); saveAppearance(storage(), `business:${businessId}`, next); window.dispatchEvent(new Event(IDENTITY_EVENT)); }} />
  </div>;
  const closeImage = () => setImage(false);
  const imageDialog = !image ? null : isBelowDesktop
    ? <BottomSheet isOpen onClose={closeImage} title={t("identity.change_image")} closeLabel={t("common.close")} snaps="fit" fitUpTo="full">{imageEditor}</BottomSheet>
    : <CenteredDialog title={t("identity.change_image")} closeLabel={t("common.close")} onClose={closeImage} returnFocusRef={imageOpener} testId="business-image-dialog">{imageEditor}</CenteredDialog>;
  return <div data-testid="business-profile-preview">
    {canEdit ? null : <SettingsReadOnly />}
    <div className="flex flex-wrap items-center gap-3">
      <BusinessMark businessId={businessId} name={title} />
      <h2 className="min-w-0 flex-1 break-words font-display text-[21px] font-medium">{title}</h2>
      {(workspace.visibleSettings?.rows ?? isolatedSettingRows(chosen)).has("image") ? <button ref={imageOpener} data-setting-row="image" data-setting-pending={imagePending && appearanceState !== "failed" ? "true" : undefined} type="button" className={quietButtonClass} disabled={imagePending && appearanceState !== "failed"} aria-busy={imagePending && appearanceState !== "failed" ? true : undefined} onClick={() => { if (imagePending) server.retry(); else setImage(true); }}>{t(imagePending && appearanceState === "failed" ? "common.retry" : "identity.change_image")}</button> : null}
    </div>
    {imagePending ? <p role={appearanceState === "failed" ? "alert" : "status"} className="mt-1 text-[14px] text-[#56635e] dark:text-white/70">{t(appearanceState === "failed" ? "common.error_occurred" : "common.loading")}</p> : null}
    {group("identity", "business.settings.profile_identity_title", <>
      <DossierRow row="name" label={t(BUSINESS_SETTING_ROWS.name.label)} value={title} wrap edit={nameEdit} below={nameBelow} />
      <DossierRow row="tax_id" label={taxIdLabel} help={t("business.settings.profile_tax_id_help")} value={taxId?.value ?? ""} empty={canEdit ? t("business.settings.profile_identity_empty") : pending} wrap flash={flashTaxId}
        action={canEdit ? <button type="button" data-testid="business-tax-id-edit" aria-label={`${t("business.settings.profile_edit")} · ${taxIdLabel}`} className={quietButtonClass} onClick={openSheet}>{t("business.settings.profile_edit")}</button> : undefined} />
      <DossierRow row="legal_name" label={t(BUSINESS_SETTING_ROWS.legal_name.label)} help={t("business.settings.profile_legal_name_help")} wrap empty={pending}
        value={legalName ? <>{legalName} <DgiiRegistryTag status="verified" /></> : taxId ? <DgiiRegistryTag status="unverified" /> : ""} />
      <DossierRow row="country" label={t(BUSINESS_SETTING_ROWS.country.label)} value={countryLabel} empty={pending} />
    </>)}
    {group("contact", "business.settings.profile_contact_title", detailRows("contact"))}
    {group("presence", "business.settings.profile_presence_title", detailRows("presence"))}
    {sheet ? <BusinessFiscalProfile profile={profile} save={saveFiscal} saveLegalName={saveLegalName} onSaved={sheetSaved} onClose={() => { setSheet(false); onDirtyChange(false); }} onDirtyChange={onDirtyChange}
      onHeldElsewhere={grant => { setSheet(false); onDirtyChange(false); chooseBusiness(grant); openPanel({ kind: "business", tab: "datos", focus: "rnc" }); }} /> : null}
    {imageDialog}
  </div>;
}
