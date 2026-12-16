import type { ReactNode } from "react";
import { cn } from "@/lib/cn";
import { SAMPLE_DATA_ALLOWED } from "@/lib/config/sample";
import { formatCount } from "@/lib/format/number";
import {
  coverageText,
  mismatchNote,
  partyRows,
  reportingPercent,
  reportingText,
  statusCounts,
  type Coverage,
  type Party,
  type StatusCounts,
} from "@/lib/results/summary";

/** Shown on every screen while the portal runs on test data (demo and development builds only). */
export function DemoBanner() {
  if (!SAMPLE_DATA_ALLOWED) return null;
  return (
    <div role="note" className="border-b border-st-flag-line bg-st-flag-bg px-4 py-2 text-sm font-semibold text-st-flag-fg md:px-8">
      <strong className="font-extrabold">Demo: test data only.</strong> Every figure is agent-reported, not an
      official or INEC result.
    </div>
  );
}

export function AgentReportedNote({ className }: { className?: string }) {
  return (
    <p className={cn("m-0 text-[13px] text-ink-muted", className)}>
      Figures come from polling-unit agents&apos; EC8A sheets (agent-reported). They are not INEC results.
    </p>
  );
}

export function Panel({ className, children, label }: { className?: string; children: ReactNode; label?: string }) {
  return (
    <section aria-label={label} className={cn("min-w-0 rounded-2xl border border-line bg-surface", className)}>
      {children}
    </section>
  );
}

export function Mono({ className, children }: { className?: string; children: ReactNode }) {
  return <span className={cn("font-mono font-semibold", className)}>{children}</span>;
}

/** Thin reporting bar plus "12 of 60" in text. The bar is decoration; the text carries the figure. */
export function ReportingBar({ coverage, className }: { coverage: Coverage; className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-2.5", className)}>
      <span aria-hidden="true" className="h-1.5 w-16 overflow-hidden rounded-full bg-line">
        <span className="block h-full bg-brand" style={{ width: `${reportingPercent(coverage)}%` }} />
      </span>
      <Mono className="text-[13px]">{reportingText(coverage)}</Mono>
    </span>
  );
}

/** Each status with its text label and count. */
export function StatusList({ statuses, className }: { statuses: Partial<StatusCounts>; className?: string }) {
  return (
    <ul className={cn("m-0 flex list-none flex-col gap-2 p-0", className)}>
      {statusCounts(statuses).map((s) => (
        <li key={s.key} className="flex items-center justify-between gap-3">
          <span className={cn("rounded-full px-2.5 py-1 text-xs font-bold", s.badgeClassName)}>{s.label}</span>
          <Mono className="text-[15px]">{formatCount(s.count)}</Mono>
        </li>
      ))}
    </ul>
  );
}

/** Every party in the response's order, with votes and share, and what the totals cover. */
export function PartyTotals({
  parties,
  totals,
  totalValid,
  coverage,
  mismatches = 0,
  ownParty = null,
}: {
  /** CLIENT_PARTY: highlighted; null highlights nothing. */
  ownParty?: string | null;
  parties: Party[];
  totals: Record<string, number>;
  /** The headline: the sum of the counted party figures. */
  totalValid: number;
  coverage: Coverage;
  /** Counted sheets whose own total differs from their party figures. */
  mismatches?: number;
}) {
  const note = mismatchNote(mismatches);
  return (
    <div className="flex flex-col gap-3">
      <ul className="m-0 grid list-none grid-cols-[repeat(auto-fill,minmax(150px,1fr))] gap-x-8 gap-y-4 p-0">
        {partyRows(parties, totals, totalValid).map((p) => (
          <li key={p.code} className="flex flex-col gap-0.5">
            <span className={cn("text-[15px] font-extrabold", ownParty && p.code === ownParty ? "text-brand" : "")}>
              {p.code}
            </span>
            <Mono className="text-[28px] leading-tight tracking-tight">{formatCount(p.votes)}</Mono>
            <span className="text-[13px] text-ink-muted">
              <Mono className="font-medium">{p.share}</Mono> of valid votes
            </span>
          </li>
        ))}
      </ul>
      <p className="m-0 text-[13px] text-ink-muted">
        Total valid votes <Mono className="text-ink">{formatCount(totalValid)}</Mono> (the party figures added up) ·{" "}
        {coverageText(coverage)}
      </p>
      {note ? <p className="m-0 text-[13px] text-ink-muted">{note}.</p> : null}
    </div>
  );
}

export function LoadState({ error, loading, children }: { error: string | null; loading: boolean; children?: ReactNode }) {
  if (loading && !error) return <p className="m-0 text-ink-muted">Loading the latest figures…</p>;
  if (error && loading)
    return (
      <p role="alert" className="m-0 rounded-xl border border-alert bg-alert-bg px-3.5 py-3 text-sm text-alert-fg">
        Could not load the figures: {error} It will try again in 30 seconds.
      </p>
    );
  return <>{children}</>;
}
