import { Suspense } from "react";
import { ElectionsView } from "./elections-view";

export const metadata = { title: "Elections" };

export default function Page() {
  return (
    <Suspense fallback={<p className="m-0 text-ink-muted">Loading…</p>}>
      <ElectionsView />
    </Suspense>
  );
}
