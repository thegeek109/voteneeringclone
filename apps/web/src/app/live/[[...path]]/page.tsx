import { LiveSite } from "@/components/live/live-site";

/**
 * The public live results site (spec 8.20). One static page for every
 * address: it reads the address in the browser and loads the published
 * snapshot from /api/v1/live, so a visitor never costs the room a query.
 * On the live host the proxy rewrites "/..." here.
 */
export default function LivePage() {
  return <LiveSite />;
}
