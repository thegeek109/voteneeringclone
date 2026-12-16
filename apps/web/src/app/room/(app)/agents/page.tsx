import { Suspense } from "react";
import { AgentsByType } from "./agents-by-type";

export const metadata = { title: "Agents" };

export default function Page() {
  return (
    <Suspense fallback={<p className="px-8 py-6 text-ink-muted">Loading the agents…</p>}>
      <AgentsByType />
    </Suspense>
  );
}
