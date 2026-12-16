import { Suspense } from "react";
import { SetupView } from "./setup-view";

export const metadata = { title: "Setup" };

export default function Page() {
  return (
    <Suspense fallback={<p className="m-0 text-ink-muted">Loading…</p>}>
      <SetupView />
    </Suspense>
  );
}
