import type { Metadata } from "next";
import { PersonalInvitationLanding } from "@/components/auth/PersonalInvitationLanding";

export const metadata: Metadata = {
  robots: { index: false, follow: false },
  referrer: "no-referrer",
};

export default async function InvitationPage({ params }: { params: Promise<{ code: string }> }) {
  const { code } = await params;
  return <PersonalInvitationLanding code={code} />;
}
