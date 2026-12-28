import { NextRequest, NextResponse } from "next/server";

import { authLinkErrorRedirect } from "./lib/auth-link-error";
import { decideBusinessOnlyWeb } from "./lib/business-only-web";
import { publishRefreshedSession } from "./lib/supabase-server";
import { personalInvitationsAvailable } from "./lib/personal-invitations-availability";
import { SCRIPT_REPORT, scriptPolicy } from "./lib/script-policy";

function decide(request: NextRequest, renderHeaders: boolean): NextResponse {
  const { pathname, search, searchParams, origin } = request.nextUrl;

  if (
    pathname === "/dev/error-screen" || pathname.startsWith("/dev/error-screen/")
  ) {
    if (process.env.NODE_ENV === "production") {
      return new NextResponse(null, { status: 404 });
    }
    return NextResponse.next(renderHeaders ? { request } : undefined);
  }

  const target = authLinkErrorRedirect({ origin, pathname, searchParams });
  if (target) return NextResponse.redirect(target);

  const decision = decideBusinessOnlyWeb({
    pathname,
    search,
  });
  if (decision.action === "redirect") {
    return NextResponse.redirect(new URL(decision.location, request.url));
  }
  return NextResponse.next(renderHeaders ? { request } : undefined);
}

export async function proxy(request: NextRequest) {
  const { nonce, policy } = scriptPolicy(request.nextUrl.pathname);
  // Set render headers before the session adapter may recreate the response.
  if (nonce) {
    request.headers.delete("Content-Security-Policy");
    request.headers.set(SCRIPT_REPORT, policy);
    request.headers.set("x-nonce", nonce);
  }
  const invitationLanding = /^\/i\/[^/]+\/?$/.test(request.nextUrl.pathname);
  let refusal: NextResponse | null = null;
  // Check before the page streams, so an unavailable invitation has a real status.
  if (invitationLanding) {
    try {
      if (!await personalInvitationsAvailable()) {
        refusal = NextResponse.rewrite(new URL("/404", request.url), { status: 404 });
      }
    } catch {
      refusal = new NextResponse(null, { status: 503 });
    }
  }
  const response = refusal ?? await publishRefreshedSession(request, decide(request, Boolean(nonce)));
  if (invitationLanding) {
    response.headers.set("Cache-Control", "no-store");
    response.headers.set("Referrer-Policy", "no-referrer");
    response.headers.set("X-Robots-Tag", "noindex, nofollow");
  }
  response.headers.set(SCRIPT_REPORT, policy);
  return response;
}

export const config = {
  matcher: [
    "/i/:code",
    "/((?!_next/static|_next/image|.*\\..*).*)",
  ],
};
