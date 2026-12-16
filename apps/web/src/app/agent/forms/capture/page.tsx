import { Suspense } from "react";
import { CaptureView } from "./capture-view";

export const metadata = { title: "Photograph the result sheet" };

export default function Page() {
  return (
    <Suspense fallback={<p className="p-5 text-ink-muted">Loading…</p>}>
      <CaptureView />
    </Suspense>
  );
}
