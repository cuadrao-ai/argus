import { redirect } from "next/navigation";
import { createClient } from "@/lib/supabase-server";
import BusinessApp from "@/components/business-app/BusinessApp";
import { DevModeBadge } from "@/components/ui/DevModeBadge";
import { authLoginPathFromSearch } from "@/lib/landing-intent";
import { classifyBusinessIdentity } from "@/lib/session-recovery";
import { BusinessInviteDoor } from "@/components/auth/BusinessInviteDoor";
import { BusinessEntryRecovery } from "@/components/status/BusinessEntryRecovery";

/** An invitation link for an address with no account yet opens sign-up. */
const invitedToSignUp = (search: Record<string, string | string[] | undefined>) => typeof search.invite === "string" && search.auth === "signup";

export const dynamic = "force-dynamic";
export const revalidate = 0;

export default async function BusinessPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const search = await searchParams;
  const transferId = typeof search.transfer === "string" ? search.transfer : undefined;
  const lifecycle: { action: "close" | "transfer"; spaceId: string } | undefined = (search.lifecycle === "close" || search.lifecycle === "transfer") && typeof search.business === "string" ? { action: search.lifecycle, spaceId: search.business } : undefined;
  if (process.env.NEXT_PUBLIC_MOCK_AUTH !== "true") {
    const outcome = await classifyBusinessIdentity(async () => {
      const supabase = await createClient();
      return supabase.auth.getUser();
    });
    if (outcome === "error") return <BusinessEntryRecovery />;
    if (outcome === "missing") {
      const authPath = authLoginPathFromSearch(search, "/biz", invitedToSignUp(search) ? "signup" : "login");
      if (typeof search.invite === "string") return <BusinessInviteDoor authPath={authPath} />;
      redirect(authPath);
    }
  }
  return (
    <main className="min-h-[100dvh] bg-background text-foreground selection:bg-black/10 dark:selection:bg-white/20">
      {search.devtools === "1" ? <DevModeBadge /> : null}
      <BusinessApp transferId={transferId} lifecycle={lifecycle} openBusiness={search.lifecycle === "manage" && typeof search.business === "string" ? search.business : undefined} />
    </main>
  );
}
