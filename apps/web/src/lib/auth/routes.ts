/**
 * Which pages need a session, and where a signed-out visitor goes instead.
 * No "@/" imports: the Node test runner loads this file directly.
 */

export const ROOM_LOGIN = "/room/login";
export const AGENT_LOGIN = "/agent/login";

/** Pages under /room and /agent that a signed-out visitor may open. */
const PUBLIC_PAGES = new Set([ROOM_LOGIN, AGENT_LOGIN]);

function under(pathname: string, prefix: string): boolean {
  return pathname === prefix || pathname.startsWith(`${prefix}/`);
}

/**
 * The sign-in page to send this visitor to, or null to let them through.
 * Only an optimistic check on the cookie: the API checks the session itself.
 */
export function signInRedirect(pathname: string, hasSession: boolean): string | null {
  const path = pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
  if (hasSession || PUBLIC_PAGES.has(path)) return null;
  if (under(path, "/room") || under(path, "/wall")) return ROOM_LOGIN;
  if (under(path, "/agent")) return AGENT_LOGIN;
  return null;
}
