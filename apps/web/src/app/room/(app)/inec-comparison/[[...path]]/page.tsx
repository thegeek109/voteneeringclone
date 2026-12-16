import { Suspense } from "react";
import { InecComparisonPage } from "@/components/inec-comparison/view";

export const metadata = { title: "INEC comparison" };

/**
 * The INEC comparison, Nigeria down to one polling unit, each with its own
 * address: /room/inec-comparison, …/zone/NC, …/state/31, …/lga/31-12,
 * …/ward/31-12-02, …/pu/31-12-02-006 (election and status filter in the query).
 * The figures load in the browser.
 */
export default function Page() {
  return (
    <Suspense fallback={<p className="m-0 text-ink-muted">Loading the comparison…</p>}>
      <InecComparisonPage />
    </Suspense>
  );
}
