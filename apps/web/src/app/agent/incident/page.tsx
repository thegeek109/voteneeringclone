import { Suspense } from "react";
import { IncidentView } from "./incident-view";

export const metadata = { title: "Report an incident" };

// Rendered on the phone only (behind Suspense, like the form screens): it reads
// the day and the room's number saved on this phone.
export default function Page() {
  return (
    <Suspense fallback={<p className="p-5 text-ink-muted">Loading…</p>}>
      <IncidentView />
    </Suspense>
  );
}
