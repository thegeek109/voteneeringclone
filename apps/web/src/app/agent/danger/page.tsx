import { Suspense } from "react";
import { DangerView } from "./danger-view";

export const metadata = { title: "I am in danger" };

// Rendered on the phone only (behind Suspense, like the form screens): it reads
// the day and the room's number saved on this phone.
export default function Page() {
  return (
    <Suspense fallback={<p className="p-5 text-ink-muted">Loading…</p>}>
      <DangerView />
    </Suspense>
  );
}
