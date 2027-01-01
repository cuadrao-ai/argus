"use client";

import { useEffect, useRef, useState } from "react";
import { classifyFailure, refusedForGood } from "@/lib/failure-screen";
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
  const { source, chosen, revision, records } = useBusiness();
  const changed = useWorkspaceChangeCount("setup");
  const allowed = canManageBusiness(chosen);
  const business = `${chosen?.space_id ?? "none"}:${chosen?.grant_id ?? "own"}`;
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const cache = useBusinessCache(source);
  const [attempt, retry] = useState(0);
  const owed = useRef<string | null>(null);
  useEffect(() => {
    if (owed.current !== business) return;
    owed.current = null;
    retry(value => value + 1);
  }, [records?.listChecks, business]);
  useEffect(() => {
    if (!allowed || !source.setup) return;
    owed.current = null;
    const controller = new AbortController();
    const keep = cache.begin<readonly BusinessSetupStep[]>(SETUP);
    source.setup(controller.signal).then(
      (setup) => { if (!controller.signal.aborted) { keep(setup.steps); setLoaded({ business, steps: setup.steps }); } },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        const kind = classifyFailure(error);
        if (kind === "session_ended" || kind === "closed" || kind === "removed" || kind === "business_closed" || refusedForGood(error)) {
          cache.forget(SETUP);
          setLoaded({ business, steps: null });
          return;
        }
        // A passing failure is not a new answer. The list's next check retries this one read.
        owed.current = business;
      },
    );
    return () => controller.abort();
  }, [allowed, source, business, revision, changed, cache, attempt]);
  if (!allowed || !source.setup) return null;
  return loaded?.business === business ? loaded.steps : cache.kept<readonly BusinessSetupStep[]>(SETUP) ?? null;
}

/** Setup is open while a required step is not done. */
export const setupOpen = (steps: readonly BusinessSetupStep[] | null): steps is readonly BusinessSetupStep[] =>
  steps !== null && steps.some((step) => step.required && !step.done);
