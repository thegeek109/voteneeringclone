import { Suspense } from "react";
import { InecListView } from "./inec-list-view";

export const metadata = { title: "INEC comparison" };

export default function Page() {
  return (
    <Suspense fallback={<p className="m-0 text-ink-muted">Loading the comparison…</p>}>
      <InecListView />
    </Suspense>
  );
}
