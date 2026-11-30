"use client";

import { useEffect } from "react";
import FullscreenLoading from "@/components/FullscreenLoading";
import { inviteLandingDoorHref } from "@/lib/business-pending-invite";

/** The private fragment never reached the server. A streaming redirect can
 * drop it, so the invite door carries it to the signed-out page in the browser. */
export function BusinessInviteDoor({ authPath }: { authPath: string }) {
  useEffect(() => {
    window.location.replace(inviteLandingDoorHref(authPath));
  }, [authPath]);
  return <FullscreenLoading />;
}
