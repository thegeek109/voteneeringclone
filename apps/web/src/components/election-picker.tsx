"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useId, useState, type ReactNode } from "react";
import { ElectionTabs } from "@/components/election-tabs";
import { TestBadge, TEST_NOTICE } from "@/components/test-election";
import { Badge, Notice } from "@/components/ui";
import { cn } from "@/lib/cn";
import { withElection } from "@/lib/results/elections";
import {
  DAYS_WITH_ARCHIVED,
  dayOptionLabel,
  isArchivedElection,
  pickDay,
  pickElection,
  visibleDays,
  type ResultsDay,
  type Tab,
} from "@/lib/results/national";
import { usePolled } from "@/lib/results/use-summary";

export interface ElectionDays {
  days: ResultsDay[] | null;
  error: string | null;
  day: ResultsDay | null;
  tab: Tab | null;
  showArchived: boolean;
  setShowArchived: (on: boolean) => void;
}

/**
 * The room's elections as the picker shows them: election days, then older
 * elections on their own (GET /results/days). Archived elections stay out
 * unless "Show archived elections" is on, or the asked-for one is archived
 * (a direct link still opens it).
 */
export function useElectionDays(electionId: string | null): ElectionDays {
  const [asked, setShowArchived] = useState(false);
  const polled = usePolled<ResultsDay[]>(DAYS_WITH_ARCHIVED, undefined, 0);
  const all = polled.data;
  const showArchived = asked || (all ? isArchivedElection(all, electionId) : false);
  const days = all ? visibleDays(all, showArchived) : null;
  const day = days ? pickDay(days, electionId) : null;
  return { days, error: polled.error, day, tab: pickElection(day, electionId), showArchived, setShowArchived };
}

export const SELECT =
  "min-h-11 w-full min-w-0 rounded-xl border-[1.5px] border-field-line bg-surface px-3 text-[15px] text-ink md:w-auto";

/**
 * One election picker for every room screen: the election-day dropdown and
 * that day's election tabs. The choice goes in the URL (?election=<id>).
 */
export function ElectionPickerView({
  state,
  onPick,
  aside,
  className,
}: {
  state: ElectionDays;
  onPick: (electionId: string) => void;
  /** Shown beside the day dropdown (e.g. "Latest result 14:05"). */
  aside?: ReactNode;
  className?: string;
}) {
  const selectId = useId();
  const { days, day, tab, showArchived, setShowArchived, error } = state;
  if (error && !days) return <Notice tone="error">Could not load the elections: {error}</Notice>;
  if (!days) return null;
  if (!day || !tab) {
    // Only test days are set up: the room never opens one by itself, so it is chosen here.
    if (days.length === 0) return null;
    return (
      <div className={cn("flex flex-col gap-1.5", className)}>
        <label htmlFor={selectId} className="text-[13px] font-bold text-ink-secondary">Election day</label>
        <select
          id={selectId}
          value=""
          onChange={(e) => {
            const t = pickElection(days[Number(e.target.value)], null);
            if (t) onPick(t.id);
          }}
          className={SELECT}
        >
          <option value="" disabled>Choose an election day</option>
          {days.map((d, i) => (
            <option key={`${d.label}-${i}`} value={i}>{dayOptionLabel(d)}</option>
          ))}
        </select>
      </div>
    );
  }
  return (
    <div className={cn("flex flex-col gap-3", className)}>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex min-w-0 flex-[1_1_320px] flex-col gap-1.5 md:flex-none">
          <label htmlFor={selectId} className="text-[13px] font-bold text-ink-secondary">Election day</label>
          <select
            id={selectId}
            value={days.indexOf(day)}
            onChange={(e) => {
              const t = pickElection(days[Number(e.target.value)], null);
              if (t) onPick(t.id);
            }}
            className={SELECT}
          >
            {days.map((d, i) => (
              <option key={`${d.label}-${i}`} value={i}>{dayOptionLabel(d)}</option>
            ))}
          </select>
        </div>
        {aside}
      </div>
      <ElectionTabs tabs={day.elections} selected={tab.id} onSelect={onPick} label="Elections on this day" />
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <label className="flex min-h-11 items-center gap-2.5 text-[14px] text-ink-secondary">
          <input
            type="checkbox"
            checked={showArchived}
            onChange={(e) => setShowArchived(e.target.checked)}
            className="size-5 accent-brand"
          />
          Show archived elections
        </label>
        {day.is_test || tab.is_test ? (
          <span className="flex flex-wrap items-center gap-2 text-[14px] text-ink-secondary">
            <TestBadge />
            {TEST_NOTICE}
          </span>
        ) : null}
        {tab.archived ? (
          <span className="flex flex-wrap items-center gap-2 text-[14px] text-ink-secondary">
            <Badge tone="warning">Archived</Badge>
            Hidden from the pickers; agents get no form. Everything sent for it is kept.
          </span>
        ) : null}
      </div>
    </div>
  );
}

/** The picker on screens that only need ?election= (Overview, Review queue, Evidence, …). */
export function ElectionPicker({ selectedId, className }: { selectedId: string | null; className?: string }) {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const state = useElectionDays(selectedId);
  return (
    <ElectionPickerView
      state={state}
      className={className}
      onPick={(id) => router.push(withElection(pathname, params.toString(), id))}
    />
  );
}
