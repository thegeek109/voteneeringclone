import { Suspense } from "react";
import { InecPuView } from "./inec-pu-view";

export const metadata = { title: "INEC comparison: polling unit" };

export default function Page() {
  return (
    <Suspense fallback={<p className="m-0 text-ink-muted">Loading the polling unit…</p>}>
      <InecPuView />
    </Suspense>
  );
}
