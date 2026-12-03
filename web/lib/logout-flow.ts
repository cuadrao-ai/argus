import type { ReactNode } from "react";
import { consumeOverlayEntriesForNavigation } from "./overlay-history";

/**
 * Ending a signed-in session in this tab. This module owns the sign-out
 * phase and the one navigation that ends it, for every way a session ends
 * while the signed-in surface is up: Cerrar sesión, a deleted account, and a
 * session that ended somewhere else. The phase leaves "idle" before any
 * sign-out step runs, so a screen that subscribes takes the signed-in surface
 * down first: nothing reads, repaints or leaves on its own while the session
 * ends. "leaving" holds until the browser has left. "ended" is a deleted
 * account whose confirmation stays up, signed out, until the person closes
 * it; then the phase turns "leaving".
 * The account boundary is told next, so the provider's SIGNED_OUT event is
 * expected and never swaps the surface for the account-changed screen. A
 * failed revocation turns the phase "failed", which brings the surface back
 * with the session in place. A second click during that attempt does not send the
 * request again. Signed out, a Business build opens the login page directly.
 * Any other build opens the
 * landing page. A deleted account goes to the landing page on every build:
 * someone who just deleted their account must not land on a Business login.
 * Its session is dead whatever the sign-out answers, so that sign-out cannot
 * fail. The way out claims every open overlay's history entry first: an
 * overlay taken down with the surface steps back over its entry a tick later,
 * and that step would cancel the navigation.
 */
export type SignOutPhase = "idle" | "leaving" | "ended" | "failed";

/** What stays on screen in place of the signed-in surface after the session ended here. `leave` is its one way out. */
export type EndedSurface = (leave: () => void) => ReactNode;

let phase: SignOutPhase = "idle";
let inFlight: Promise<"left" | "failed"> | null = null;
let surface: (() => ReactNode) | null = null;
const listeners = new Set<() => void>();

function enter(next: SignOutPhase): void {
  if (phase === next) return;
  phase = next;
  for (const listener of listeners) listener();
}

export function signOutPhase(): SignOutPhase {
  return phase;
}

/** The deleted account's confirmation, for the screen that took the signed-in surface down. */
export function endedSurface(): ReactNode {
  return surface?.() ?? null;
}

export function subscribeSignOutPhase(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function resetLeavingSession(): void {
  inFlight = null;
  surface = null;
  enter("idle");
}
export type LeaveSessionDeps = {
  boundary: { beginConversion: () => void; finishConversion: (userId: string | null) => void };
  currentUserId: string | null;
  signOut: () => Promise<{ revocation: "complete" | "failed"; cookieSync?: "cleared" | "failed" }>;
  clearLocalState: () => void;
  navigate: (href: string) => void;
  businessBuild: boolean;
  /** The account was just deleted. `confirmation` is what tells the person so; null when nothing on screen does. */
  accountDeleted?: { confirmation: EndedSurface | null };
};

export function signedOutLanding(businessBuild: boolean, accountDeleted = false): string {
  return businessBuild && !accountDeleted ? "/?auth=login" : "/";
}

async function leaveSessionOnce(deps: LeaveSessionDeps): Promise<"left" | "failed"> {
  const confirmation = deps.accountDeleted?.confirmation;
  let closed: Promise<void> | null = null;
  if (confirmation) {
    closed = new Promise((close) => {
      surface = () => confirmation(() => { enter("leaving"); close(); });
    });
    enter("ended");
  } else {
    enter("leaving");
  }
  deps.boundary.beginConversion();
  let failed = false;
  try {
    const result = await deps.signOut();
    failed = result.revocation === "failed" || result.cookieSync === "failed";
  } catch {
    failed = true;
  }
  if (failed && !deps.accountDeleted) {
    deps.boundary.finishConversion(deps.currentUserId);
    enter("failed");
    return "failed";
  }
  deps.clearLocalState();
  await closed;
  consumeOverlayEntriesForNavigation();
  deps.navigate(signedOutLanding(deps.businessBuild, Boolean(deps.accountDeleted)));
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

/**
 * The session ended without a sign-out here: it ended somewhere else. The
 * surface comes down the same way and `leave` runs once. While this tab is
 * ending the session itself, that ending owns the way out.
 */
export function leaveEndedElsewhere(leave: () => void): void {
  if (phase === "leaving" || phase === "ended") return;
  enter("leaving");
  consumeOverlayEntriesForNavigation();
  leave();
}
