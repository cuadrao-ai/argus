import { authLoginPathFromSearch } from "./landing-intent";

export type BusinessOnlyDecision =
  | { action: "next" }
  | { action: "redirect"; location: string };

const CONSUMER_PREFIXES = ["/chat", "/login", "/signup"] as const;

function normalizePath(pathname: string): string {
  if (pathname.length > 1 && pathname.endsWith("/")) {
    return pathname.slice(0, -1);
  }
  return pathname || "/";
}

function lastSegmentHasExtension(pathname: string): boolean {
  const segment = pathname.split("/").pop() ?? "";
  return segment.includes(".");
}

function authMode(search: string): string | null {
  const params = new URLSearchParams(
    search.startsWith("?") ? search.slice(1) : search,
  );
  return params.get("auth");
}

export function decideBusinessOnlyWeb(input: {
  pathname: string;
  search: string;
}): BusinessOnlyDecision {
  const pathname = normalizePath(input.pathname);
  if (lastSegmentHasExtension(pathname)) return { action: "next" };
  const consumer =
    pathname === "/" ||
    CONSUMER_PREFIXES.some(
      (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
    );
  if (!consumer) return { action: "next" };

  if (pathname === "/") {
    const mode = authMode(input.search);
    if (mode === "login" || mode === "signup") return { action: "next" };
  }

  return {
    action: "redirect",
    location: authLoginPathFromSearch(input.search),
  };
}
