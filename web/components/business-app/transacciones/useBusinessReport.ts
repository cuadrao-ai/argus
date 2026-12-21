"use client";

import { useEffect, useMemo, useSyncExternalStore } from "react";
import { getChosenGrant, subscribeChosenGrant } from "@/lib/business-grant";
import { createBusinessReportController, liveReportingTransport, type ReportingTransport } from "@/lib/business-reporting-wire";
import type { ReportRequest, ReportScope } from "@/lib/business-reports-api";
import { businessScope, screenCache } from "@/lib/read-cache";
import { useReadCache } from "../read-cache-context";

export function useBusinessReport(scope: ReportScope, initial?: { request: ReportRequest; anchor: string | null }, transport?: ReportingTransport) {
  const { userId, businessId, grantId } = scope;
  // Bound to this controller's grant, not the chosen one: a switch must revoke the controller, not rebuild it.
  const readCache = useReadCache();
  const cache = useMemo(() => screenCache(readCache, businessScope(grantId), transport ?? liveReportingTransport), [readCache, grantId, transport]);
  const controller = useMemo(() => createBusinessReportController({ userId, businessId, grantId }, initial?.request, transport, cache, initial?.anchor), [userId, businessId, grantId, initial, transport, cache]);
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot, controller.getSnapshot);
  useEffect(() => {
    void controller.load();
    void controller.listViews();
    const unsubscribe = subscribeChosenGrant(() => { if (getChosenGrant() !== grantId) controller.revoke(); });
    return () => { unsubscribe(); controller.dispose(); };
  }, [controller, grantId]);
  return { controller, state };
}
