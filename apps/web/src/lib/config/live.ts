/**
 * The public live results site (spec 8.20). NEXT_PUBLIC_LIVE_URL is fixed
 * at build time (e.g. "https://live.voteneering.ng"); while it is not set,
 * the site is the room host's own /live.
 */
export const LIVE_SITE_URL = liveSiteUrl(process.env.NEXT_PUBLIC_LIVE_URL);

export function liveSiteUrl(value: string | undefined): string {
  const url = (value ?? "").trim().replace(/\/+$/, "");
  return /^https?:\/\/[^\s/]+/.test(url) ? url : "/live";
}
