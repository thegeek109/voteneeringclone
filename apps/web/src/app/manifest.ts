import type { MetadataRoute } from "next";
import { SITE } from "@/lib/config/site";

/**
 * The installable app (agents add it to the home screen). It opens on the
 * agent home; a signed-out agent is sent to sign-in with the Agent tab chosen.
 */
export default function manifest(): MetadataRoute.Manifest {
  return {
    name: SITE.name,
    short_name: SITE.shortName,
    description: "Private election situation room. Authorised users only.",
    id: "/agent",
    start_url: "/agent",
    scope: "/",
    display: "standalone",
    orientation: "portrait",
    background_color: "#FBFAF7",
    theme_color: "#071D36",
    icons: [
      { src: "/icons/icon-192.png", sizes: "192x192", type: "image/png", purpose: "any" },
      { src: "/icons/icon-512.png", sizes: "512x512", type: "image/png", purpose: "any" },
      { src: "/icons/icon-maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
  };
}
