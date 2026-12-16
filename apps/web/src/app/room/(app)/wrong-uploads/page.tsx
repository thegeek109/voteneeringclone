import { Suspense } from "react";
import { WrongUploadsView } from "./wrong-uploads-view";

export const metadata = { title: "Wrong uploads" };

export default function Page() {
  return (
    <Suspense fallback={<p className="m-0 text-ink-muted">Loading wrong uploads…</p>}>
      <WrongUploadsView />
    </Suspense>
  );
}
