"use client";

import { useEffect, useRef, useState } from "react";
import styles from "./auth-entry.module.css";
import FullscreenLoading from "@/components/FullscreenLoading";
import { CuadraoLockup } from "@/components/CuadraoLockup";
import { useRouter } from "next/navigation";
import AuthForm, {
  type AuthFormSubmission,
} from "@/components/auth/AuthForm";
import { InviteLandingHero } from "@/components/auth/InviteLandingHero";
import { SettingsMenu } from "@/components/SettingsMenu";
import { useTranslation } from "react-i18next";
import { DevModeBadge } from "@/components/ui/DevModeBadge";
import {
  getMe,
  loginWithEmail,
  logoutFromApi,
  normalizeApiLanguage,
  signupWithEmail,
} from "@/lib/argus-api";
import { sessionEndedNotice } from "@/lib/failure-screen";
import {
  captureLandingIntentFromLocation,
  postAuthPath,
} from "@/lib/landing-intent";
import { loadInviteLanding, type InviteLanding } from "@/lib/business-invite-landing";
import { capturePendingInvite } from "@/lib/business-pending-invite";
import { landingLanguageChoices, normalizeEnabledLanguage, type ArgusLanguage } from "@/lib/language-features";
import { saveProfileLanguage } from "@/lib/profile-writes";
import { completeAuthVerification } from "@/lib/auth-verification";

type AuthMode = "signup" | "login";

function authModeFromLocation(): AuthMode {
  if (typeof window === "undefined") return "login";
  const mode = new URLSearchParams(window.location.search).get("auth");
  return mode === "signup" ? "signup" : "login";
}

function skipAuthenticatedRedirect(): boolean {
  if (typeof window === "undefined") return true;
  const params = new URLSearchParams(window.location.search);
  const authMode = params.get("auth");
  return (
    params.get("preview") === "true" ||
    authMode === "signup" ||
    authMode === "login"
  );
}

export default function LandingPage() {
  const { t, i18n } = useTranslation();
  const router = useRouter();
  const isMockAuth = process.env.NEXT_PUBLIC_MOCK_AUTH === "true";
  const [authMode, setAuthMode] = useState<AuthMode>("login");
  const [isCheckingSession, setIsCheckingSession] = useState(true);
  const [verificationFailed, setVerificationFailed] = useState(false);
  const [sessionEnded, setSessionEnded] = useState(false);
  const [inviteLanding, setInviteLanding] = useState<InviteLanding>(null);
  const inviteLookup = useRef<Promise<InviteLanding> | null>(null);
  useEffect(() => {
    inviteLookup.current ??= loadInviteLanding();
    const lookup = inviteLookup.current;
    captureLandingIntentFromLocation();
    capturePendingInvite();
    const nextAuthMode = authModeFromLocation();
    setAuthMode(nextAuthMode);
    setSessionEnded(sessionEndedNotice(window.location.search));
    const verification = completeAuthVerification();
    let cancelled = false;
    (async () => {
      try {
        const [verified, landing] = await Promise.all([verification, lookup]);
        if (cancelled) return;
        setInviteLanding(landing);
        if (verified === "failed") {
          setVerificationFailed(true);
          setAuthMode("login");
          setIsCheckingSession(false);
          return;
        }
        if (verified === "none" && skipAuthenticatedRedirect()) {
          setIsCheckingSession(false);
          return;
        }
        const meResponse = await getMe();
        if (cancelled) return;
        if (meResponse === null) {
          setIsCheckingSession(false);
          return;
        }
        if (meResponse.account_kind !== "registered") {
          await logoutFromApi().catch(() => undefined);
          if (cancelled) return;
          setIsCheckingSession(false);
          return;
        }
        router.replace(postAuthPath());
      } catch {
        if (cancelled) return;
        setIsCheckingSession(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [router]);

  const updateAuthMode = (nextMode: AuthMode) => {
    setAuthMode(nextMode);
    if (typeof window === "undefined") return;

    const params = new URLSearchParams(window.location.search);
    params.set("auth", nextMode);

    const query = params.toString();
    const nextUrl = `${window.location.pathname}${query ? `?${query}` : ""}${window.location.hash}`;
    window.history.replaceState(null, "", nextUrl);
  };
  // A language chosen on this page before signing in is saved on the account after sign-in.
  const [chosenLanguage, setChosenLanguage] = useState<ArgusLanguage | null>(null);
  const shownLanguage = normalizeEnabledLanguage(i18n.resolvedLanguage ?? i18n.language);
  const otherLanguages = landingLanguageChoices(shownLanguage);
  const chooseLanguage = async (code: ArgusLanguage) => {
    await i18n.changeLanguage(code);
    setChosenLanguage(code);
  };
  const handleAuthSubmit = async (submission: AuthFormSubmission) => {
    const allowMockSignupNetwork =
      process.env.NEXT_PUBLIC_E2E_ALLOW_MOCK_SIGNUP === "true" &&
      submission.mode === "signup";
    if (isMockAuth && !allowMockSignupNetwork) {
      router.replace(postAuthPath());
      router.refresh();
      return;
    }

    if (submission.mode === "signup") {
      const result = await signupWithEmail({
        email: submission.email,
        password: submission.password,
        language: normalizeApiLanguage(i18n.resolvedLanguage ?? i18n.language),
        display_name: submission.displayName || null,
      });
      if (result.needsEmailConfirmation) {
        return { status: "email_confirmation_required" as const };
      }
      router.replace(postAuthPath());
      router.refresh();
      return;
    }

    await loginWithEmail({
      email: submission.email,
      password: submission.password,
    });
    await continueWithChosenLanguage();
    router.refresh();
  };

  async function continueWithChosenLanguage(signal?: AbortSignal) {
    // The choice made on this page outlives the sign-in: saved on the
    // account now, so the workspace does not switch back to the account's
    // earlier language. A failed save keeps the shown language for this visit.
    if (chosenLanguage) {
      await saveProfileLanguage(i18n, chosenLanguage, { onSaved: () => undefined }).catch(() => false);
    }
    // Sign-in or recovery chosen while the save ran wins, so the signed-in home is not entered.
    if (signal?.aborted) return;
    router.replace(postAuthPath());
  }

  const finishConfirmedSignup = async ({ signal }: { signal: AbortSignal }) => {
    await continueWithChosenLanguage(signal);
    if (signal.aborted) return;
    router.refresh();
  };

  if (isCheckingSession) {
    return (
      <>
        <DevModeBadge />
        <FullscreenLoading />
      </>
    );
  }

  return (
    <>
      <DevModeBadge />
      <main
        data-auth-split="true"
        className={`${styles.screen} group/auth relative flex min-h-[100dvh] w-full flex-col justify-between overflow-hidden bg-[#fafbf8] px-6 py-8 md:px-12 dark:bg-[#172b26] min-[80rem]:data-[auth-split=true]:grid min-[80rem]:data-[auth-split=true]:grid-cols-2 min-[80rem]:data-[auth-split=true]:p-0`}
      >
        <SettingsMenu />

        <div data-auth-logo="true" className="flex flex-grow items-center justify-center group-data-[auth-split=true]/auth:pb-[34px] group-data-[auth-split=true]/auth:pt-16 min-[80rem]:group-data-[auth-split=true]/auth:px-12 min-[80rem]:group-data-[auth-split=true]/auth:py-24">
          <h1 className="z-10 max-w-full select-none" aria-label="Cuadrao">
            <CuadraoLockup width={268} />
          </h1>
        </div>

        <div data-auth-brand="cuadrao" className="relative z-10 flex w-full flex-col items-center gap-6 pb-2 md:pb-4 min-[80rem]:group-data-[auth-split=true]/auth:justify-center min-[80rem]:group-data-[auth-split=true]/auth:px-12 min-[80rem]:group-data-[auth-split=true]/auth:py-24">
          <div className="w-full max-w-sm md:group-data-[auth-split=true]/auth:max-w-xl">
            <InviteLandingHero mode={authMode} landing={inviteLanding} />
            {sessionEnded && authMode === "login" ? (
              <p role="status" data-testid="session-ended" className="mb-4 text-center text-[16px] text-[#2f5a49]">
                {t("auth.screen.session_ended", "Your session ended. Sign in again.")}
              </p>
            ) : null}
            {verificationFailed ? <p role="alert">{t("auth.errors.unauthorized", "We couldn’t verify those account details. Check them and try again.")}</p> : null}
            <AuthForm
              emailFirst
              mode={authMode}
              brand="cuadrao"
              onModeChange={updateAuthMode}
              onSubmit={handleAuthSubmit}
              onEmailConfirmed={finishConfirmedSignup}
              />
          </div>

          {otherLanguages.length > 0 ? (
            <p className="text-[13px] tracking-wide text-black/60 dark:text-white/60" data-testid="auth-language-switch">
              {otherLanguages.map((language) => (
                <button
                  key={language.code}
                  type="button"
                  lang={language.code}
                  className="min-h-11 rounded-full px-3 font-medium underline-offset-4 transition-opacity hover:opacity-80 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2f5a49]/40"
                  onClick={() => void chooseLanguage(language.code)}
                >
                  {language.name}
                </button>
              ))}
            </p>
          ) : null}

        </div>
      </main>
    </>
  );
}
