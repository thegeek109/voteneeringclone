import { Suspense } from "react";
import { FlagsView } from "./flags-view";

export const metadata = { title: "Review queue" };

export default function Page() {
  return (
    <Suspense fallback={<p className="m-0 text-ink-muted">Loading the review queue…</p>}>
      <FlagsView />
    </Suspense>
  );
}
