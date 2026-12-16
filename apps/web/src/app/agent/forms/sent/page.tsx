import { Suspense } from "react";
import { SentView } from "./sent-view";

export const metadata = { title: "Result sent" };

export default function Page() {
  return (
    <Suspense fallback={<p className="p-5 text-ink-muted">Loading…</p>}>
      <SentView />
    </Suspense>
  );
}
