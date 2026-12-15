import { NextRequest, NextResponse } from "next/server";

import { authLinkErrorRedirect } from "./lib/auth-link-error";
import { decideBusinessOnlyWeb } from "./lib/business-only-web";
import { publishRefreshedSession } from "./lib/supabase-server";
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
  const response = await publishRefreshedSession(request, decide(request, Boolean(nonce)));
  response.headers.set(SCRIPT_REPORT, policy);
  return response;
}

export const config = {
  matcher: [
    "/((?!_next/static|_next/image|.*\\..*).*)",
  ],
};
