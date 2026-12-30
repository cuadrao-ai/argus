import type { TFunction } from "i18next";
import { BUSINESS_VISIT_TOAST_SCOPE, showUndoFailed } from "../foundation/toast-outcomes";
import { showToast } from "../foundation/toasts";

/** What a customer's list and panel say after a change, on the connected screen and in the full invoicing shell. */
export const customerSaved = (t: TFunction) => showToast({ kind: "success", text: t("business.invoicing.customer_saved") });
export const customerRestored = (t: TFunction) => showToast({ kind: "success", text: t("business.invoicing_preview.customers_restored_notice") });
/** `restore` rejects when the customer did not come back; the notice then offers to try again. */
export function customerArchived(t: TFunction, restore: () => Promise<void>) {
  let shown: number;
  const undo = () => void restore().catch(() => { shown = showUndoFailed(t, BUSINESS_VISIT_TOAST_SCOPE, undo, shown); });
  shown = showToast({ kind: "success", text: t("business.invoicing_preview.customers_archived_notice"), scope: BUSINESS_VISIT_TOAST_SCOPE, action: { label: t("business.transactions.undo"), run: undo } });
}
