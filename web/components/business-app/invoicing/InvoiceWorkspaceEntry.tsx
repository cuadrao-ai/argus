"use client";

import { lazy, Suspense } from "react";
import { useTranslation } from "react-i18next";
import type { InvoiceScope } from "@/lib/business-invoices-api";
import { recordsCurrencySchema } from "@/lib/business-reports-api";
import type { InvoiceCapabilities } from "./ConnectedInvoicingWorkspace";
import { useBusiness, type BusinessDirectoryStatus } from "../BusinessWorkspace";
import { formatBusinessName } from "../business-format";
import { quietButtonClass } from "../business-ui";

const ConnectedInvoicingWorkspace = lazy(() => import("./ConnectedInvoicingWorkspace")), InvoicingPreview = lazy(() => import("./InvoicingPreview"));

/** The Facturación screen, mounted only while the workspace offers it (`invoicingShown`); `sample` is the design sample. */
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
  const failed = <div role="alert"><p>{t("business.invoicing.load_failed")}</p><button type="button" className={quietButtonClass} onClick={onRetry}>{t("common.retry")}</button></div>;
  const loading = <p role="status">{t("common.loading")}</p>;
  // A finished read is known whether it answered or failed: the rule Registros waits on (`useTransacciones`).
  const noCurrency = records.workspace || records.error || records.serverReference ? failed : loading;
  if (sample) return currency.success ? <Suspense fallback={loading}><InvoicingPreview currency={currency.data} /></Suspense> : noCurrency;
  if (!scope && directoryStatus === "loading") return loading;
  if (!scope) return directoryStatus === "failed" ? failed : <p role="alert">{t("business.invoicing.access")}</p>;
  if (!currency.success) return noCurrency;
  return <>{directoryStatus === "failed" ? failed : null}<Suspense fallback={loading}><ConnectedInvoicingWorkspace scope={scope} business={formatBusinessName(business, t("business.overview.title"))} capabilities={capabilities} currency={currency.data} /></Suspense></>;
}
