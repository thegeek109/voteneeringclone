import type { Metadata, Viewport } from "next";
import { Schibsted_Grotesk } from "next/font/google";
import "./live.css";

// The live site's own text face (spec 8.20); figures stay in IBM Plex Mono.
const schibsted = Schibsted_Grotesk({
  variable: "--font-schibsted",
  subsets: ["latin"],
  weight: ["400", "500", "600", "700", "800", "900"],
});

export const metadata: Metadata = {
  title: { absolute: "Voteneering Live" },
  description:
    "Party agents' figures beside INEC's from IReV, polling unit by polling unit. Not official results: only INEC's declaration is final.",
  applicationName: "Voteneering Live",
  manifest: null,
  appleWebApp: { title: "Voteneering Live", capable: false },
};

export const viewport: Viewport = {
  themeColor: "#0B1426",
  colorScheme: "light",
};

export default function LiveLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <div className={`${schibsted.variable} live-site`}>{children}</div>;
}
