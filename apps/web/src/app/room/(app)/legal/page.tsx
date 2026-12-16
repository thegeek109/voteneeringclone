import { Suspense } from "react";
import { LegalDeskView } from "./legal-desk-view";

export const metadata = { title: "Legal desk" };

export default function Page() {
  return (
    <Suspense fallback={<p className="m-0 text-ink-muted">Loading the legal desk…</p>}>
      <LegalDeskView />
    </Suspense>
  );
}
