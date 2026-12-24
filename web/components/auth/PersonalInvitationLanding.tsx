"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import FullscreenLoading from "@/components/FullscreenLoading";
import { RecoveryShell } from "./RecoveryShell";
import RequestAccess from "./RequestAccess";
import { signedInHomePath } from "@/lib/landing-intent";
import { getSupabaseClient } from "@/lib/supabase-client";

export function PersonalInvitationLanding({ code }: { code: string }) {
  const router = useRouter();
  const [ready, setReady] = useState(false);
  useEffect(() => {
    let current = true;
    async function checkSession() {
      try {
        const session = await getSupabaseClient()?.auth.getSession();
        if (!current) return;
        if (session?.data.session) { router.replace(signedInHomePath()); return; }
      } catch { if (!current) return; }
      setReady(true);
    }
    void checkSession();
    return () => { current = false; };
  }, [router]);
  if (!ready) return <FullscreenLoading />;
  return <RecoveryShell>
    <RequestAccess embedded invitationCode={code} onShowSignup={() => router.push("/?auth=signup")} onShowLogin={() => router.push("/?auth=login")} />
  </RecoveryShell>;
}
