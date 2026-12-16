import { Suspense } from "react";
import { EvidenceView } from "./evidence-view";

export const metadata = { title: "Evidence" };

export default function Page() {
  return (
    <Suspense fallback={<p className="m-0 text-ink-muted">Loading…</p>}>
      <EvidenceView />
    </Suspense>
  );
}
