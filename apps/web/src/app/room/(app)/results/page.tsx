import { Suspense } from "react";
import { ResultsView } from "./results-view";

export const metadata = { title: "Results" };

export default function Page() {
  return (
    <Suspense fallback={<p className="px-8 py-6 text-ink-muted">Loading the latest figures…</p>}>
      <ResultsView />
    </Suspense>
  );
}
