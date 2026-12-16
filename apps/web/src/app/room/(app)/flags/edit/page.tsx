import { Suspense } from "react";
import { EditView } from "./edit-view";

export const metadata = { title: "Edit result" };

export default function Page() {
  return (
    <Suspense fallback={<p className="m-0 text-ink-muted">Loading the result…</p>}>
      <EditView />
    </Suspense>
  );
}
