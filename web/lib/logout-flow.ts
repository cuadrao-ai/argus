/**
 * Leaving a signed-in session in one click. This module owns the sign-out
 * phase and the one navigation that ends it. The phase turns "leaving" at
 * the tap, before any sign-out step runs, so a screen that subscribes takes
 * the signed-in surface down first: nothing reads, repaints or leaves on its
 * own while the session ends. It stays "leaving" until the browser has left.
 * The account boundary is told next, so the provider's SIGNED_OUT event is
 * expected and never swaps the surface for the account-changed screen. A
 * failed revocation turns the phase "failed", which brings the surface back
 * with the session in place. A second click during that attempt does not send the
 * request again. Signed out, a Business build opens the login page directly.
 * Any other build opens the
 * landing page. A session that ended because the account was deleted goes to
 * the landing page on every build: someone who just deleted their account
 * must not land on a Business login.
 */
export type SignOutPhase = "idle" | "leaving" | "failed";

let phase: SignOutPhase = "idle";
let inFlight: Promise<"left" | "failed"> | null = null;
const listeners = new Set<() => void>();

function enter(next: SignOutPhase): void {
  if (phase === next) return;
  phase = next;
  for (const listener of listeners) listener();
}

export function signOutPhase(): SignOutPhase {
  return phase;
}

export function subscribeSignOutPhase(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function resetLeavingSession(): void {
  inFlight = null;
  enter("idle");
}
export type LeaveSessionDeps = {
  boundary: { beginConversion: () => void; finishConversion: (userId: string | null) => void };
  currentUserId: string | null;
  /** Resolves null when the session already ended elsewhere and no sign-out is owed. */
  signOut: () => Promise<{ revocation: "complete" | "failed"; cookieSync?: "cleared" | "failed" } | null>;
  clearLocalState: () => void;
  navigate: (href: string) => void;
  businessBuild: boolean;
  /** The account was deleted and the session already ended: nothing to sign out of, and no Business login to land on. */
  accountDeleted?: boolean;
};

export function signedOutLanding(businessBuild: boolean, accountDeleted = false): string {
  return businessBuild && !accountDeleted ? "/?auth=login" : "/";
}

async function leaveSessionOnce(deps: LeaveSessionDeps): Promise<"left" | "failed"> {
  enter("leaving");
  deps.boundary.beginConversion();
  let failed = false;
  try {
    const result = await deps.signOut();
    failed = result?.revocation === "failed" || result?.cookieSync === "failed";
  } catch {
    failed = true;
  }
  if (failed) {
    deps.boundary.finishConversion(deps.currentUserId);
    enter("failed");
    return "failed";
  }
  deps.clearLocalState();
  deps.navigate(signedOutLanding(deps.businessBuild, deps.accountDeleted));
  return "left";
}

export function leaveSession(deps: LeaveSessionDeps): Promise<"left" | "failed"> {
  if (inFlight) return inFlight;
  const flight = leaveSessionOnce(deps).finally(() => {
    if (inFlight === flight) inFlight = null;
  });
  inFlight = flight;
  return flight;
}
