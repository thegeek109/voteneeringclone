import { Suspense } from "react";
import { ConfirmView } from "./confirm-view";

export const metadata = { title: "Check the figures" };

export default function Page() {
  return (
    <Suspense fallback={<p className="p-5 text-ink-muted">Loading…</p>}>
      <ConfirmView />
    </Suspense>
  );
}
