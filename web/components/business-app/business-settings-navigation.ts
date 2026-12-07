import type { GrantedSpace } from "@/lib/business-api";
import type { ProvidedDetailField } from "@/app/design-workspace/businessProfilePreviewState";
import { businessLifecycleControlsEnabled } from "@/lib/private-alpha-flags";
import type { BusinessDataSource } from "./business-data";

export const BUSINESS_TAB_LABELS = {
  datos: "business.settings.tab_datos",
  correo: "business.settings.tab_correo",
  equipo: "business.settings.tab_equipo",
  propiedad: "business.settings.tab_propiedad",
} as const;
export type BusinessTab = keyof typeof BUSINESS_TAB_LABELS;

export function canSeeBusinessOwnership(space: GrantedSpace | null, mode: BusinessDataSource["mode"]): boolean {
  return space?.permissions?.includes("assign_owner") === true && mode === "live" && businessLifecycleControlsEnabled();
}

export function profileDetailLabelKey(field: ProvidedDetailField, otherCountry = false) {
  return `business.settings.profile_${field}${otherCountry ? "_other" : ""}`;
}

export function profileTaxIdLabelKey(type?: "rnc" | "cedula" | null) {
  return type ? `business.dgii.tax_id_${type}` : "business.dgii.tax_id_label";
}

export const BUSINESS_SETTING_ROWS = {
  image: { tab: "datos", label: "identity.change_image", show: "manage" },
  name: { tab: "datos", label: "business.dgii.business_name" },
  tax_id: { tab: "datos", label: "business.dgii.tax_id_label" },
  legal_name: { tab: "datos", label: "business.dgii.legal_name.label" },
  country: { tab: "datos", label: "workspace_setup_preview.operating_country" },
  address: { tab: "datos", label: profileDetailLabelKey("address") },
  province: { tab: "datos", label: profileDetailLabelKey("province") },
  municipality: { tab: "datos", label: profileDetailLabelKey("municipality") },
  email: { tab: "datos", label: profileDetailLabelKey("email") },
  phone: { tab: "datos", label: profileDetailLabelKey("phone") },
  website: { tab: "datos", label: profileDetailLabelKey("website") },
  description: { tab: "datos", label: profileDetailLabelKey("description") },
  reading: { tab: "correo", label: "business.activity.switch_label" },
  reception_email: { tab: "correo", label: "business.reception.email_title", show: "email" },
  senders: { tab: "correo", label: "business.reception.senders.list_title", show: "emailManage" },
  invite: { tab: "equipo", label: "workspace_setup_preview.batch_title", show: "invite" },
  transfer: { tab: "propiedad", label: "business.lifecycle.transfer.title", show: "transfer" },
  close: { tab: "propiedad", label: "business.lifecycle.close.action", show: "ownership" },
} as const satisfies Record<string, { tab: BusinessTab; label: string; show?: string }>;

export type BusinessSetting = keyof typeof BUSINESS_SETTING_ROWS;

type SettingsVisibility = {
  canManage: boolean; canInvite: boolean; emailAvailable: boolean; canOwn: boolean; canTransfer: boolean;
};

export function visibleBusinessSettings({ canManage, canInvite, emailAvailable, canOwn, canTransfer }: SettingsVisibility) {
  return (Object.keys(BUSINESS_SETTING_ROWS) as BusinessSetting[]).filter(id => {
    const row = BUSINESS_SETTING_ROWS[id];
    switch ("show" in row ? row.show : null) {
      case "manage": return canManage;
      case "invite": return canInvite;
      case "email": return emailAvailable;
      case "emailManage": return emailAvailable && canManage;
      case "transfer": return canOwn && canTransfer;
      case "ownership": return canOwn;
      default: return true;
    }
  });
}
