"use client";

import { useEffect, useState } from "react";
import { businessReceivingAddress, type BusinessEmailIntake } from "@/lib/business-email";
import type { BusinessDataSource } from "./business-data";
import { useReceivingChannels } from "./business-context";
import { useBusiness } from "./BusinessWorkspace";
import { useBusinessCache } from "./read-cache-context";

/** The receiving address as the server last gave it, shared by every screen that shows or offers it. */
export const EMAIL_INTAKE = ["email-intake"];
const OFF = {};

/** The Business's receipt forwarding address, or null while unknown or when email intake is off. */
export function useForwardAddress(): string | null {
  const { source, revision } = useBusiness();
  const channels = useReceivingChannels();
  return useSourceForwardAddress(channels.email.available ? source : null, revision);
}

/** The same address for a caller above the Business context; a null source reads nothing. */
export function useSourceForwardAddress(source: BusinessDataSource | null, revision = 0): string | null {
  const [loaded, setLoaded] = useState<{ source: BusinessDataSource; revision: number; address: string | null } | null>(null);
  const cache = useBusinessCache(source ?? OFF);
  useEffect(() => {
    if (!source?.emailIntake) { setLoaded(null); return undefined; }
    let live = true;
    const keep = cache.begin<BusinessEmailIntake>(EMAIL_INTAKE);
    source.emailIntake().then((intake) => {
      keep(intake);
      if (live) setLoaded({ source, revision, address: businessReceivingAddress(intake) });
    }).catch(() => {
      if (live) setLoaded({ source, revision, address: null });
    });
    return () => {
      live = false;
    };
  }, [source, revision, cache]);
  if (!source) return null;
  if (loaded?.source === source && loaded.revision === revision) return loaded.address;
  const kept = cache.kept<BusinessEmailIntake>(EMAIL_INTAKE);
  return kept ? businessReceivingAddress(kept) : null;
}
