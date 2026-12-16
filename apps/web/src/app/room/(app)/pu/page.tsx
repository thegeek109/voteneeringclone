import { Suspense } from "react";
import { PuView } from "./pu-view";

export const metadata = { title: "Polling unit" };

export default function Page() {
  return (
    <Suspense fallback={<p className="m-0 text-ink-muted">Loading the polling unit…</p>}>
      <PuView />
    </Suspense>
  );
}
