import type { NextConfig } from "next";

/** FastAPI base URL. The browser only ever talks to this app; /api/v1 is
 * forwarded so the session cookie stays first-party. Read at build time:
 * changing it on a host needs a rebuild. */
const API_URL = (process.env.API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");

// On a hosted build (Vercel or Render), forwarding to 127.0.0.1 would
// silently break every API call, so refuse to build without API_URL.
if ((process.env.VERCEL || process.env.RENDER) && !process.env.API_URL) {
  throw new Error("API_URL is not set. Set it to the API's public address, e.g. https://<name>.onrender.com");
}

const nextConfig: NextConfig = {
  /* config options here */
  cacheComponents: true,
  partialPrefetching: true,
  experimental: {
    // Next buffers every request body up to this size, rewrites included.
    // The 10 MB default cut off EC8A photo uploads forwarded to the local
    // dev store (the per-election limit can be up to 30 MB). In production
    // /api goes straight to FastAPI and photos straight to R2.
    proxyClientMaxBodySize: "32mb",
    // Issuing PINs for a whole LGA hashes each one on purpose (slow, about
    // 70 ms a PIN, up to 1,000 per call): longer than the default 30 s.
    proxyTimeout: 180_000,
  },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async rewrites() {
    return [
      {
        source: "/api/v1/:path*",
        destination: `${API_URL}/api/v1/:path*`,
      },
    ];
  },
};

export default nextConfig;
