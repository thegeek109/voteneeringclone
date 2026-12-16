/**
 * Built-in sample data (the TEST fixtures used while an API endpoint does not
 * exist yet), the "Demo: test data only" banner and the link to the demo
 * screens. Allowed in development; in a production build only when the build
 * opts in with NEXT_PUBLIC_ALLOW_SAMPLE_DATA=1 (a demo deployment). A real
 * production build never shows sample figures: a missing endpoint is an error.
 *
 * No "@/" imports: the Node test runner loads this file directly.
 */
export function sampleAllowed(nodeEnv: string | undefined, flag: string | undefined): boolean {
  return nodeEnv !== "production" || flag === "1";
}

// Written out in full so Next.js inlines both values at build time.
export const SAMPLE_DATA_ALLOWED = sampleAllowed(process.env.NODE_ENV, process.env.NEXT_PUBLIC_ALLOW_SAMPLE_DATA);
