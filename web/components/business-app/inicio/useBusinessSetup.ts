"use client";

import { useEffect, useState } from "react";
import type { BusinessSetupStep } from "@/lib/business-setup-api";
import { useBusiness } from "../BusinessWorkspace";
import { canManageBusiness } from "../business-ui";
import { useBusinessCache } from "../read-cache-context";
import { useWorkspaceChangeCount } from "../workspace-changes";

const SETUP = ["setup"];

type Loaded = { business: string; steps: readonly BusinessSetupStep[] | null };

/**
 * The selected Business's setup steps as the server answered them, or null while unknown, unreadable, or for
 * someone who may not configure this Business. Null shows no guide: progress is never guessed. A reload asks
 * again and keeps the last answer for the same Business until the new one lands.
 */
export function useBusinessSetup(): readonly BusinessSetupStep[] | null {
  const { source, chosen, revision } = useBusiness();
  const changed = useWorkspaceChangeCount("setup");
  const allowed = canManageBusiness(chosen);
  const business = `${chosen?.space_id ?? "none"}:${chosen?.grant_id ?? "own"}`;
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const cache = useBusinessCache(source);
  useEffect(() => {
    if (!allowed || !source.setup) return;
    const controller = new AbortController();
    const keep = cache.begin<readonly BusinessSetupStep[]>(SETUP);
    source.setup(controller.signal).then(
      (setup) => { if (!controller.signal.aborted) { keep(setup.steps); setLoaded({ business, steps: setup.steps }); } },
      () => { if (!controller.signal.aborted) setLoaded({ business, steps: null }); },
    );
    return () => controller.abort();
  }, [allowed, source, business, revision, changed, cache]);
  if (!allowed || !source.setup) return null;
  return loaded?.business === business ? loaded.steps : cache.kept<readonly BusinessSetupStep[]>(SETUP) ?? null;
}

/** Setup is open while a required step is not done. */
export const setupOpen = (steps: readonly BusinessSetupStep[] | null): steps is readonly BusinessSetupStep[] =>
  steps !== null && steps.some((step) => step.required && !step.done);
