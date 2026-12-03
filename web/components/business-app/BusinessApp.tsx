"use client";

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { endedSurface } from "@/lib/logout-flow";
import { useSignOutPhase } from "@/lib/use-sign-out-phase";
import { getSupabaseClient } from "@/lib/supabase-client";
import { closedGrantToShow, setChosenGrant, synchronizeBusinessAccount } from "@/lib/business-grant";
import { capturePendingInvite } from "@/lib/business-pending-invite";
import { classifyBusinessIdentity, createSessionRecovery, type SessionRecoveryState } from "@/lib/session-recovery";
import FullscreenLoading, { FullscreenLoadingBoundary } from "@/components/FullscreenLoading";
import { SessionRecoveryScreen } from "@/components/status/SessionRecoveryScreen";
import { SessionRecoveryContext, useSessionRecoveryState } from "@/components/status/session-recovery-context";
import ChatInterface from "@/components/chat/ChatInterface";
import ConversationShellGuard from "@/components/chat/ConversationShellGuard";
import BusinessNamingProvider from "./BusinessNamingProvider";
import ConversationUnavailableNotice from "./ConversationUnavailableNotice";
import BusinessConsentGate from "./BusinessConsentGate";
import { BusinessConsentTestProvider } from "./business-consent-context";
import { MOCK_AUTH_CONSENT_USER_ID } from "@/lib/business-privacy-notice";
import { BusinessWorkspaceProvider } from "./BusinessWorkspace";
import { liveBusinessDataSource, type BusinessDataSource } from "./business-data";
import { createFixtureBusinessDataSource, type FixtureOptions } from "./fixture-data";
import { getBusinessDirectory } from "@/lib/business-api";
import BusinessLifecycleEntry from "./BusinessLifecycleEntry";
import BusinessTransferEntry from "./BusinessTransferEntry";
import { businessLifecycleControlsEnabled } from "@/lib/private-alpha-flags";
import { primaryButtonClass } from "./business-ui";

/** `openBusiness` is a Business the address names (the closed-Business email's link): the shell opens in it. */
type BusinessAppProps = { sample?: FixtureOptions; transferId?: string; lifecycle?: { action: "close" | "transfer"; spaceId: string }; openBusiness?: string };
type DirectoryState = { scope: SessionRecoveryState; attempt: number; home: "workspace" | "unavailable"; closedGrants: ReadonlySet<string> };
const NONE_CLOSED: ReadonlySet<string> = new Set();

async function verifyBusinessAccess(userId: string, signal: AbortSignal): Promise<"allowed" | "missing" | "error"> {
  const outcome = await classifyBusinessIdentity(async () => getSupabaseClient()?.auth.getUser(), userId);
  if (outcome !== "allowed") return outcome;
  signal.throwIfAborted();
  await getBusinessDirectory(signal, userId);
  return "allowed";
}

export default function BusinessApp(props: BusinessAppProps) {
  return <FullscreenLoadingBoundary><BusinessAppContent {...props} /></FullscreenLoadingBoundary>;
}

function BusinessAppContent({ sample, transferId, lifecycle, openBusiness }: BusinessAppProps) {
  const { t } = useTranslation();
  const [source] = useState<BusinessDataSource>(() =>
    sample ? createFixtureBusinessDataSource(sample) : liveBusinessDataSource,
  );
  const [recovery] = useState(() => createSessionRecovery({ onIdentityChange: synchronizeBusinessAccount, verifyAccess: verifyBusinessAccess }));
  const checkSession = !sample && process.env.NEXT_PUBLIC_MOCK_AUTH !== "true";
  const session = useSessionRecoveryState(recovery, checkSession);
  const owner = session.kind === "same-owner" ? session.userId : undefined;
  const scopeKey = session.kind === "same-owner" ? `${session.userId}/${session.scope}` : "fixture";
  const discoverDirectory = source.mode === "live" && !lifecycle && !transferId;
  const [directory, setDirectory] = useState<DirectoryState | null>(null);
  const [attempt, setAttempt] = useState(0);
  const signOut = useSignOutPhase();
  useEffect(() => { capturePendingInvite(); }, []);
  useEffect(() => {
    if (!discoverDirectory || (checkSession && !owner)) return;
    const controller = new AbortController();
    const stop = recovery.onRetire(() => { controller.abort(); setDirectory(null); });
    const current = () => !controller.signal.aborted && recovery.getSnapshot() === session;
    void getBusinessDirectory(controller.signal, owner).then(({ spaces, closed_spaces: closed }) => {
      if (!current()) return;
      const named = openBusiness ? [...spaces, ...closed].find(space => space.space_id === openBusiness)?.grant_id : undefined;
      const shown = named ?? (spaces.length ? null : closedGrantToShow(closed));
      if (shown) setChosenGrant(shown);
      if (openBusiness) {
        const url = new URL(window.location.href);
        url.searchParams.delete("lifecycle");
        url.searchParams.delete("business");
        window.history.replaceState(window.history.state, "", url);
      }
      setDirectory({ scope: session, attempt, home: "workspace", closedGrants: new Set(closed.map(space => space.grant_id)) });
    }).catch((error: unknown) => {
      const problem = error as { code?: string; status?: number } | null;
      const home = problem?.code === "business_unavailable" || problem?.status === 404 ? "workspace" : "unavailable";
      if (current()) setDirectory({ scope: session, attempt, home, closedGrants: NONE_CLOSED });
    });
    return () => { stop(); controller.abort(); };
  }, [discoverDirectory, checkSession, recovery, session, owner, attempt, openBusiness]);
  if (signOut === "leaving") return <FullscreenLoading />;
  if (signOut === "ended") return endedSurface();
  if (checkSession && session.kind !== "same-owner") {
    if (session.kind === "pending") return <FullscreenLoading />;
    return <SessionRecoveryScreen state={session.kind} busy={session.busy} onRetry={recovery.retry} continueDisabled={session.kind === "different-owner" && !session.canContinue} onContinue={() => recovery.continueTo(() => window.location.replace("/biz"))} />;
  }
  if (lifecycle?.action === "close" && businessLifecycleControlsEnabled()) return <BusinessLifecycleEntry key={`${scopeKey}/${lifecycle.spaceId}`} spaceId={lifecycle.spaceId} />;
  const currentDirectory = directory?.scope === session && directory.attempt === attempt ? directory : null;
  const lifecycleHome = discoverDirectory ? currentDirectory?.home ?? "loading" : "workspace";
  if (lifecycleHome === "loading") return <FullscreenLoading />;
  if (lifecycleHome === "unavailable") return <main className="space-y-4 p-6"><p role="alert">{t("business.lifecycle.errors.discovery")}</p><button type="button" className={primaryButtonClass} onClick={() => setAttempt(value => value + 1)}>{t("common.retry")}</button></main>;
  const consentUserId = sample || process.env.NEXT_PUBLIC_MOCK_AUTH === "true" ? MOCK_AUTH_CONSENT_USER_ID : owner;
  const workspace = (
    <SessionRecoveryContext.Provider value={recovery}>
      <BusinessWorkspaceProvider key={scopeKey} userId={process.env.NEXT_PUBLIC_MOCK_AUTH === "true" ? MOCK_AUTH_CONSENT_USER_ID : owner ?? null} source={source}>
        <BusinessNamingProvider>
          <ConversationShellGuard />
          <ConversationUnavailableNotice />
          <ChatInterface />
          {!sample && (transferId || lifecycle) ? <BusinessTransferEntry transferId={transferId} startSpaceId={lifecycle?.spaceId} /> : null}
        </BusinessNamingProvider>
      </BusinessWorkspaceProvider>
    </SessionRecoveryContext.Provider>
  );
  if (sample) return <BusinessConsentTestProvider accepted>{workspace}</BusinessConsentTestProvider>;
  if (!consentUserId) return workspace;
  return (
    <BusinessConsentGate key={scopeKey} source={source} closedGrants={currentDirectory?.closedGrants ?? NONE_CLOSED}>
      {workspace}
    </BusinessConsentGate>
  );
}
