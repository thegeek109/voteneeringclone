import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { SESSION_COOKIE } from "@/lib/api/session";
import { signInRedirect } from "@/lib/auth/routes";
import { hostName, liveHosts, routeLiveHost } from "@/lib/live/site";

/**
 * Two jobs.
 *
 * 1. The public live site's own host (LIVE_HOSTS, e.g. "live.voteneering.ng";
 *    read when the server starts, no rebuild needed) serves only the live
 *    pages, their data (/api/v1/live/*) and the app's static files. The room,
 *    the agent app and every other API route are not there (404).
 *
 * 2. Elsewhere, an optimistic check only: no session cookie means "go and
 *    sign in". The API checks the session, role and LGA/ward scope on every
 *    request, and each signed-in page sends the visitor back here if the API
 *    says 401.
 */
const LIVE_HOSTS = liveHosts(process.env.LIVE_HOSTS);

export function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  if (LIVE_HOSTS.size > 0 && LIVE_HOSTS.has(hostName(request.headers.get("host")))) {
    const decision = routeLiveHost(pathname);
    if (decision.action === "next") return NextResponse.next();
    if (decision.action === "rewrite") return NextResponse.rewrite(new URL(decision.to + search, request.url));
    return new NextResponse("Not found", { status: 404, headers: { "content-type": "text/plain" } });
  }
  const target = signInRedirect(pathname, request.cookies.has(SESSION_COOKIE));
  return target ? NextResponse.redirect(new URL(target, request.url)) : NextResponse.next();
}

export const config = {
  // Every request but the build's static files: on the live host the proxy
  // must see every address to refuse the ones that are not the live site.
  matcher: ["/((?!_next/static|_next/image).*)"],
};
