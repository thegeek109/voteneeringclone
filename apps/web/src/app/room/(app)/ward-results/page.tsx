import { Suspense } from "react";
import { CollationResultsView } from "@/components/collation/collation-results-view";

export const metadata = { title: "Ward results" };

export default function Page() {
  return (
    <Suspense fallback={<p className="px-8 py-6 text-ink-muted">Loading the ward results…</p>}>
      <CollationResultsView level="ward" />
    </Suspense>
  );
}
