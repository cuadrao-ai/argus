"use client";

import { useSyncExternalStore } from "react";
import { signOutPhase, subscribeSignOutPhase, type SignOutPhase } from "./logout-flow";

const idle = (): SignOutPhase => "idle";

export function useSignOutPhase(): SignOutPhase {
  return useSyncExternalStore(subscribeSignOutPhase, signOutPhase, idle);
}
