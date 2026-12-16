import { Suspense } from "react";
import { SituationView } from "@/components/situation/situation-view";
import { STATE_CODES } from "@/lib/situation/situation";

export const metadata = { title: "State" };

/** One page for every state (INEC codes 01 to 37); the figures load in the browser. */
export function generateStaticParams() {
  return STATE_CODES.map((code) => ({ code }));
}

export default function Page({ params }: { params: Promise<{ code: string }> }) {
  return (
    <Suspense fallback={<p className="m-0 text-sr-muted">Loading the state…</p>}>
      <StateRoute params={params} />
    </Suspense>
  );
}

async function StateRoute({ params }: Pick<{ params: Promise<{ code: string }> }, "params">) {
  const { code } = await params;
  return <SituationView stateCode={code} />;
}
