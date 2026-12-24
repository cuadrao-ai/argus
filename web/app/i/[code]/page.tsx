import { notFound } from "next/navigation";
import type { Metadata } from "next";
import { PersonalInvitationLanding } from "@/components/auth/PersonalInvitationLanding";
import { personalInvitationsAvailable } from "@/lib/personal-invitations-availability";

export const metadata: Metadata = {
  robots: { index: false, follow: false },
  referrer: "no-referrer",
};

export default async function InvitationPage({ params }: { params: Promise<{ code: string }> }) {
  if (!await personalInvitationsAvailable()) notFound();
  const { code } = await params;
  return <PersonalInvitationLanding code={code} />;
}
