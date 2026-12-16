import { Suspense } from "react";
import { ExecutiveView } from "./executive-view";

export const metadata = { title: "Your race" };

export default function Page() {
  return (
    <Suspense fallback={<p role="status" className="p-4 text-[15px] text-[#5b6576]">Loading…</p>}>
      <ExecutiveView />
    </Suspense>
  );
}
