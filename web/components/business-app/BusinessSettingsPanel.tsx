"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import { useBusiness, type BusinessFocus, type BusinessTab } from "./BusinessWorkspace";
import { canManageBusiness } from "./business-ui";
import BusinessLifecycleControls from "./BusinessLifecycleControls";
import BusinessProfilePreview from "@/app/design-workspace/BusinessProfilePreview";
import BusinessAccessPreview from "@/app/design-workspace/BusinessAccessPreview";
import BusinessReception from "./BusinessReception";
import { BUSINESS_SETTING_ROWS, BUSINESS_TAB_LABELS, canSeeBusinessOwnership } from "./business-settings-navigation";
import { useBusinessSettingFocus } from "./useBusinessSettingFocus";
import { PageHeading } from "./foundation/PageHeading";
import { SettingsLayout } from "./foundation/SettingsLayout";

/** The tab each jump lands on. A jump to a tab this person does not have lands on Perfil with nothing in focus. */
const FOCUS_TAB: Record<BusinessFocus, BusinessTab> = { rnc: "datos", reading: "correo", invite: "equipo" };

/**
 * Negocio: Perfil · Recepción · Acceso · Propiedad. Acceso needs `manage`. Propiedad needs `assign_owner`, a live
 * Business and its switch. `focus` is where another screen sent the person: that row washes and takes the focus.
 */
export default function BusinessSettingsPanel({ tab = "datos" }: { tab?: BusinessTab }) {
  const { t } = useTranslation();
  const { chosen, openPanel, guardPanel, panel, source } = useBusiness();
  const manager = canManageBusiness(chosen);
  const owns = canSeeBusinessOwnership(chosen, source.mode);
  const tabs = (Object.keys(BUSINESS_TAB_LABELS) as BusinessTab[])
    .filter(key => key === "equipo" ? manager : key === "propiedad" ? owns : true)
    .map(key => ({ key, label: t(BUSINESS_TAB_LABELS[key]) }));
  const shown = tabs.some(item => item.key === tab) ? tab : "datos";
  const section = useRef<HTMLElement>(null);
  const settingRequest = panel.kind === "business" && panel.setting && BUSINESS_SETTING_ROWS[panel.setting].tab === shown ? panel : null;
  useBusinessSettingFocus(section, settingRequest);

  // Every jump is a new panel object, so the same row can wash again.
  const focus = panel.kind === "business" ? panel.focus : undefined;
  const [flash, setFlash] = useState<{ focus: BusinessFocus; n: number } | null>(null);
  useEffect(() => {
    if (focus) setFlash((last) => ({ focus, n: (last?.n ?? 0) + 1 }));
  }, [panel, focus]);
  const flashFor = (target: BusinessFocus) => (flash?.focus === target && FOCUS_TAB[target] === shown ? flash.n : undefined);

  // Unsaved text in Perfil holds every way out of it: another tab, another screen, another Business.
  // The guard reads the ref, so a step that reports itself clean and leaves in the same turn is not held.
  const dirty = useRef(false);
  const [leaving, setLeaving] = useState<{ proceed: () => void } | null>(null);
  const [discarded, setDiscarded] = useState(0);
  const onDirtyChange = useCallback((next: boolean) => { dirty.current = next; }, []);
  useEffect(() => guardPanel((_next, proceed) => { if (dirty.current) setLeaving({ proceed }); else proceed(); }), [guardPanel]);

  return (
    <section ref={section} data-testid="business-settings">
      {/* Same heading group as the main screens; adding documents is not a Negocio task, so no Agregar here. */}
      <PageHeading screen="business" />
      <SettingsLayout tabs={<SegmentedControl testId="business-settings-tabs" label={t("business.settings.title")} value={shown} onChange={(next) => openPanel({ kind: "business", tab: next })} segments={tabs} />}>
        {shown === "datos" ? <BusinessProfilePreview key={`${chosen?.space_id}:${discarded}`} flashTaxId={flashFor("rnc")} onDirtyChange={onDirtyChange} /> : null}
        {shown === "correo" ? <BusinessReception key={chosen?.space_id} flashReading={flashFor("reading")} /> : null}
        {shown === "equipo" ? <BusinessAccessPreview key={chosen?.space_id} flashInvite={flashFor("invite")} /> : null}
        {shown === "propiedad" ? <BusinessLifecycleControls key={chosen?.space_id} spaceId={chosen?.space_id} /> : null}
      </SettingsLayout>
      <ConfirmDialog
        isOpen={leaving !== null}
        title={t("business.settings.profile_discard_title")}
        description={t("business.settings.profile_discard_detail")}
        confirmLabel={t("business.settings.profile_discard")}
        cancelLabel={t("business.settings.profile_keep_editing")}
        onCancel={() => setLeaving(null)}
        onConfirm={() => {
          const go = leaving?.proceed;
          setLeaving(null); dirty.current = false; setDiscarded((count) => count + 1);
          go?.();
        }}
      />
    </section>
  );
}
