"use client";

import { lazy, Suspense, type ComponentType } from "react";
import { useTranslation } from "react-i18next";
import type { InvoiceScope } from "@/lib/business-invoices-api";
import { recordsCurrencySchema } from "@/lib/business-reports-api";
import type { InvoiceCapabilities } from "./ConnectedInvoicingWorkspace";
import { useBusiness, type BusinessDirectoryStatus } from "../BusinessWorkspace";
import { formatBusinessName } from "../business-format";
import { quietButtonClass } from "../business-ui";

function NotLoaded({ onRetry }: { onRetry?: () => void }) {
  const { t } = useTranslation();
  return <div role="alert"><p>{t("business.invoicing.load_failed")}</p><button type="button" className={quietButtonClass} onClick={onRetry}>{t("common.retry")}</button></div>;
}
/** Code that failed to load stays failed for the page, so what shows in its place loads the page again. */
export function loadedLater<Props extends object>(load: () => Promise<{ default: ComponentType<Props> }>) {
  return lazy(() => load().catch((error): { default: ComponentType<Props> } => {
    console.error("Failed to load the invoicing code", error);
    return { default: () => <NotLoaded onRetry={() => window.location.reload()} /> };
  }));
}
const ConnectedInvoicingWorkspace = loadedLater(() => import("./ConnectedInvoicingWorkspace")), InvoicingPreview = loadedLater(() => import("./InvoicingPreview"));

/** The Facturación screen, mounted only while the workspace offers it (`invoicingShown`); `sample` asks for the full invoicing shell. */
export default function InvoiceWorkspaceEntry({ scope, business, capabilities, sample, directoryStatus, onRetry }: {
  directoryStatus?: BusinessDirectoryStatus;
  onRetry?: () => void;
  scope: InvoiceScope | null;
  business: string;
  capabilities: InvoiceCapabilities;
  sample: boolean;
}) {
  const { t } = useTranslation();
  const { records } = useBusiness();
  // The list opens in the currency Registros opens in: the workspace answer's.
  const currency = recordsCurrencySchema.safeParse(records.workspace?.records_default_currency);
  const failed = <NotLoaded onRetry={onRetry} />;
  const loading = <p role="status">{t("common.loading")}</p>;
  // A finished read is known whether it answered or failed: the rule Registros waits on (`useTransacciones`).
  const noCurrency = records.workspace || records.error || records.serverReference ? failed : loading;
  if (sample) return currency.success ? <Suspense fallback={loading}><InvoicingPreview currency={currency.data} /></Suspense> : noCurrency;
  if (!scope && directoryStatus === "loading") return loading;
  if (!scope) return directoryStatus === "failed" ? failed : <p role="alert">{t("business.invoicing.access")}</p>;
  if (!currency.success) return noCurrency;
  return <>{directoryStatus === "failed" ? failed : null}<Suspense fallback={loading}><ConnectedInvoicingWorkspace scope={scope} business={formatBusinessName(business, t("business.overview.title"))} capabilities={capabilities} currency={currency.data} /></Suspense></>;
}
