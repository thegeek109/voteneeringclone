import { Suspense } from "react";
import { SituationView } from "@/components/situation/situation-view";

export const metadata = { title: "Overview" };

export default function Page() {
  return (
    <Suspense fallback={<p className="m-0 text-sr-muted">Loading the situation…</p>}>
      <SituationView />
    </Suspense>
  );
}
