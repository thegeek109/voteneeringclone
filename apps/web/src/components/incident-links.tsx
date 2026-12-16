import Link from "next/link";

/** On the agent's home on election day: "Report an incident" and "I am in danger". */
export function IncidentLinks() {
  return (
    <section aria-label="Incidents" className="flex flex-col gap-2">
      <h2 className="text-[15px] font-bold">Something wrong?</h2>
      <div className="grid grid-cols-2 gap-2">
        <Link
          href="/agent/incident"
          className="flex min-h-12 items-center justify-center rounded-xl border-[1.5px] border-line bg-surface px-3 text-center text-[15px] font-bold text-ink no-underline"
        >
          Report an incident
        </Link>
        <Link
          href="/agent/danger"
          className="flex min-h-12 items-center justify-center rounded-xl border-2 border-alert bg-alert-bg px-3 text-center text-[15px] font-bold text-alert-fg no-underline"
        >
          I am in danger
        </Link>
      </div>
    </section>
  );
}
