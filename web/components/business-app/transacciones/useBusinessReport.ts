"use client";

import { useContext, useEffect, useMemo, useSyncExternalStore } from "react";
import { getChosenGrant, subscribeChosenGrant } from "@/lib/business-grant";
import { createBusinessReportController, liveReportingTransport, type ReportingTransport } from "@/lib/business-reporting-wire";
import type { ReportRequest, ReportScope } from "@/lib/business-reports-api";
import { businessScope, screenCache } from "@/lib/read-cache";
import { ReadCacheContext } from "../read-cache-context";

export function useBusinessReport(scope: ReportScope, initial?: ReportRequest, transport?: ReportingTransport) {
  const { userId, businessId, grantId } = scope;
  // The report keeps answers for the grant it belongs to; a switch revokes it rather than starting another.
  const readCache = useContext(ReadCacheContext);
  const cache = useMemo(() => screenCache(readCache, businessScope(grantId), transport ?? liveReportingTransport), [readCache, grantId, transport]);
  const controller = useMemo(() => createBusinessReportController({ userId, businessId, grantId }, initial, transport, cache), [userId, businessId, grantId, initial, transport, cache]);
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot, controller.getSnapshot);
  useEffect(() => {
    void controller.load();
    void controller.listViews();
    const unsubscribe = subscribeChosenGrant(() => { if (getChosenGrant() !== grantId) controller.revoke(); });
    return () => { unsubscribe(); controller.dispose(); };
  }, [controller, grantId]);
  return { controller, state };
}
