"use client";

import { TestBadge } from "@/components/test-election";
import { cn } from "@/lib/cn";

/** One line drawing per election type (20 px, stroke only). */
const ICON: Record<string, string> = {
  // A flag on a pole: the whole country.
  presidential: "M5 17V3 M5 4h9l-2 3 2 3H5",
  // Columns under a roof: the Senate.
  senate: "M3 7l7-4 7 4 M4 8h12 M6 9v6 M10 9v6 M14 9v6 M3 17h14",
  // Rows of seats: the House of Representatives.
  house_of_reps: "M3 15h14 M5 11h10 M7 7h6 M3 15v2 M17 15v2",
  // A house: the state's government.
  governorship: "M3 9l7-5 7 5 M5 8v8h10V8 M8 16v-4h4v4",
  // A meeting table with seats: the State House of Assembly.
  state_assembly: "M4 10h12 M6 10v5 M14 10v5 M4 6a1.5 1.5 0 1 0 0 .1 M10 5a1.5 1.5 0 1 0 0 .1 M16 6a1.5 1.5 0 1 0 0 .1",
};

export interface ElectionTab {
  id: string;
  type: string;
  type_label: string;
  seat_label: string;
  /** A test election: the tab carries a TEST label. */
  is_test?: boolean;
}

/**
 * The election tabs of a day: icon, name and seat line ("109 seats",
 * "28 states"). One row; on a phone the row scrolls sideways.
 */
export function ElectionTabs({
  tabs,
  selected,
  onSelect,
  label = "Elections on this day",
  className,
}: {
  tabs: ElectionTab[];
  selected: string | null;
  onSelect: (id: string) => void;
  label?: string;
  className?: string;
}) {
  return (
    <div role="tablist" aria-label={label} className={cn("flex min-w-0 max-w-full flex-nowrap gap-2 overflow-x-auto pb-1", className)}>
      {tabs.map((e) => {
        const on = e.id === selected;
        return (
          <button
            key={e.id}
            type="button"
            role="tab"
            aria-selected={on}
            onClick={() => onSelect(e.id)}
            className={cn(
              "flex min-h-12 flex-none items-center gap-2.5 whitespace-nowrap rounded-xl border-[1.5px] px-3.5 py-1.5 text-left",
              on ? "border-brand bg-brand text-on-brand" : "border-line bg-surface text-ink",
            )}
          >
            {ICON[e.type] ? (
              <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true" className="flex-none">
                <path d={ICON[e.type]} fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            ) : null}
            <span className="flex flex-col items-start">
              <span className="flex items-center gap-1.5 text-[15px] font-bold">
                {e.is_test ? <TestBadge /> : null}
                {e.type_label}
              </span>
              <span className={cn("font-mono text-[12px]", on ? "" : "text-ink-muted")}>{e.seat_label}</span>
            </span>
          </button>
        );
      })}
    </div>
  );
}
