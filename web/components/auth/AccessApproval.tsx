"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useTranslation } from "react-i18next";
import { CircleCheck, LoaderCircle } from "lucide-react";
import FullscreenLoading from "@/components/FullscreenLoading";
import { RecoveryShell } from "@/components/auth/RecoveryShell";
import { NotFoundScreen } from "@/components/status/NotFoundScreen";
import { ServerErrorScreen } from "@/components/status/ServerErrorScreen";
import { apiFetch } from "@/lib/argus-api";
import { authLoginPathFromSearch } from "@/lib/landing-intent";
import { referenceCode } from "@/lib/failure-screen";
import styles from "./recovery.module.css";

type Approval = {
  email: string;
  state: "waiting" | "approved" | "already_approved" | "mail_failed";
};
type Screen =
  | { kind: "loading" | "forbidden" | "not_found" }
  | { kind: "error"; reference: string }
  | { kind: "ready"; answer: Approval };

export function AccessApproval({ requestId }: { requestId: string }) {
  const { t } = useTranslation();
  const router = useRouter();
  const [screen, setScreen] = useState<Screen>({ kind: "loading" });
  const [busy, setBusy] = useState(false);
  const inFlight = useRef<AbortController | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const path = `/auth/access-requests/${encodeURIComponent(requestId)}`;

  const act = useCallback(async (approve: boolean) => {
    if (inFlight.current) return;
    const controller = new AbortController();
    inFlight.current = controller;
    if (approve) setBusy(true);
    else setScreen({ kind: "loading" });
    try {
      const answer = await apiFetch<Approval>(approve ? `${path}/approve` : path, {
        method: approve ? "POST" : "GET",
        cache: "no-store",
        signal: controller.signal,
      });
      if (!controller.signal.aborted) setScreen({ kind: "ready", answer });
    } catch (error) {
      if (controller.signal.aborted) return;
      const status = (error as { status?: number } | null)?.status;
      if (status === 401) {
        setScreen({ kind: "loading" });
        router.replace(authLoginPathFromSearch("", path));
      } else if (status === 403) setScreen({ kind: "forbidden" });
      else if (status === 404) setScreen({ kind: "not_found" });
      else setScreen({ kind: "error", reference: referenceCode(error) });
    } finally {
      if (inFlight.current === controller) {
        inFlight.current = null;
        setBusy(false);
      }
    }
  }, [path, router]);

  useEffect(() => {
    void act(false);
    return () => {
      inFlight.current?.abort();
      inFlight.current = null;
    };
  }, [act]);

  useEffect(() => {
    if (screen.kind === "ready" || screen.kind === "forbidden") heading.current?.focus();
  }, [screen]);

  if (screen.kind === "loading") return <FullscreenLoading />;
  if (screen.kind === "not_found") return <NotFoundScreen />;
  if (screen.kind === "error") return <ServerErrorScreen reference={screen.reference} onRetry={() => void act(false)} />;

  const answer = screen.kind === "ready" ? screen.answer : null;
  const stage = answer?.state ?? "forbidden";
  const canAct = stage === "waiting" || stage === "mail_failed";
  return (
    <RecoveryShell>
      <div className={styles.center}>
        {stage === "approved" || stage === "already_approved" ? <CircleCheck className={styles.statusIcon} aria-hidden="true" /> : null}
        <h1 ref={heading} tabIndex={-1} className={styles.title} aria-live="polite">
          {t(`auth.access_approval.${stage}`, { email: answer?.email })}
        </h1>
        {canAct ? (
          <button type="button" aria-busy={busy} disabled={busy} onClick={() => void act(true)}
            className={`${styles.primary} ${styles.form} auth-primary`}>
            {busy ? <LoaderCircle className="size-4 animate-spin" aria-hidden="true" /> : null}
            {t(stage === "mail_failed" ? "common.retry" : "auth.access_approval.approve")}
          </button>
        ) : null}
      </div>
    </RecoveryShell>
  );
}
