import type { Metadata } from "next";
import { AccessApproval } from "@/components/auth/AccessApproval";

export const metadata: Metadata = {
  robots: { index: false, follow: false },
  referrer: "no-referrer",
};

export default async function AccessApprovalPage({ params }: {
  params: Promise<{ requestId: string }>;
}) {
  const { requestId } = await params;
  return <AccessApproval requestId={requestId} />;
}
