import { Suspense } from "react";
import { IncidentsView } from "./incidents-view";

export const metadata = { title: "Incidents" };

export default function Page() {
  return (
    <Suspense fallback={<p className="m-0 text-ink-muted">Loading incidents…</p>}>
      <IncidentsView />
    </Suspense>
  );
}
