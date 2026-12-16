"use client";

import Link from "next/link";
import { useId, useState } from "react";
import { SELECT } from "@/components/election-picker";
import { api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { dayOptionLabel, type ResultsDay } from "@/lib/results/national";
import {
  checkBody,
  checkButton,
  checkNote,
  displayName,
  routeFor,
  segments,
  STATUS_LABEL,
  STATUS_TOKEN,
  withQuery,
  type Check,
  type Counts,
  type Crumb,
  type Status,
} from "@/lib/inec-comparison/comparison";

export const CARD = "rounded-[14px] border border-line bg-surface";
export const H2 = "m-0 font-display text-xl font-extrabold text-sr-head";

/** Nigeria › North Central › Plateau › … with the current place last. */
export function Crumbs({ crumbs, election, show }: { crumbs: Crumb[]; election: string | null; show: Status | null }) {
  return (
    <nav aria-label="Where you are" className="flex flex-wrap items-center gap-x-1">
      {crumbs.map((c, i) => {
        const last = i === crumbs.length - 1;
        return (
          <span key={`${c.level}-${c.within ?? ""}-${c.code ?? ""}`} className="flex items-center gap-1">
            {last ? (
              <span aria-current="page" className={cn("flex min-h-11 items-center px-1 text-sm font-extrabold text-ink", c.level === "polling_unit" && "font-mono")}>
                {displayName(c.level, c.name)}
              </span>
            ) : (
              <Link
                href={withQuery(routeFor(c.level, c.code, c.within), { election, show })}
                className="flex min-h-11 items-center px-1 text-sm font-semibold text-sr-link underline-offset-2 hover:underline"
              >
                {displayName(c.level, c.name)}
              </Link>
            )}
            {last ? null : (
              <span aria-hidden="true" className="text-ink-muted">
                ›
              </span>
            )}
          </span>
        );
      })}
    </nav>
  );
}

export function StatusPill({ status, large = false }: { status: Status; large?: boolean }) {
  const t = STATUS_TOKEN[status];
  return (
    <span
      className={cn(
        "inline-block whitespace-nowrap rounded-full font-bold",
        large ? "px-3.5 py-1.5 text-sm font-extrabold" : "px-2.5 py-0.5 text-xs",
        t.badgeBg,
        t.badgeFg,
      )}
    >
      {STATUS_LABEL[status]}
    </span>
  );
}

/** The four-colour bar; the colours not picked are dimmed. */
export function StatusBar({ counts, picked, label, thick = false }: { counts: Counts; picked: Status | null; label?: string; thick?: boolean }) {
  return (
    <div
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      className={cn("flex gap-0.5 overflow-hidden bg-surface-sunken", thick ? "h-2.5 rounded-[5px]" : "h-2 rounded")}
    >
      {segments(counts, picked).map((s) => (
        <span key={s.status} className={cn("block h-full", STATUS_TOKEN[s.status].bar, s.dim && "opacity-20")} style={{ width: s.width }} />
      ))}
    </div>
  );
}

/** Title, sub-line, the "Election day" dropdown, that day's election tabs and "Check INEC now". */
export function Heading({
  title,
  titleMono = false,
  sub,
  days,
  day,
  electionId,
  onPick,
  onPickDay,
  check,
  onChecked,
}: {
  title: string;
  titleMono?: boolean;
  sub: string;
  /** Every election day the picker lists; the dropdown switches between them. */
  days: ResultsDay[] | null;
  day: ResultsDay | null;
  electionId: string | null;
  onPick: (id: string) => void;
  onPickDay: (day: ResultsDay) => void;
  check: Check | null;
  onChecked: (c: Check) => void;
}) {
  const selectId = useId();
  const dayIndex = days && day ? days.indexOf(day) : -1;
  return (
    <div className="flex flex-wrap items-end gap-x-9 gap-y-3">
      <div className="flex min-w-0 flex-col gap-1">
        <h1 className={cn("m-0 text-[34px] leading-[1.05] text-sr-head sm:text-[44px]", titleMono && "font-mono tracking-normal")}>{title}</h1>
        <div className="max-w-[640px] text-[15px] leading-normal text-ink-muted">{sub}</div>
      </div>
      <div className="flex min-w-[min(100%,680px)] flex-1 flex-col gap-3">
        {/* The election day, as on Results: each day's elections are the tabs below. */}
        {days && dayIndex >= 0 ? (
          <div className="flex min-w-0 flex-col gap-1.5">
            <label htmlFor={selectId} className="text-[13px] font-bold text-ink-secondary">Election day</label>
            <select
              id={selectId}
              value={dayIndex}
              onChange={(e) => onPickDay(days[Number(e.target.value)])}
              className={SELECT}
            >
              {days.map((d, i) => (
                <option key={`${d.label}-${i}`} value={i}>{dayOptionLabel(d)}</option>
              ))}
            </select>
          </div>
        ) : null}
        {/* Tabs and "Check INEC now" travel together: on a narrow screen they wrap
            under the title as one row, the button still at the right. */}
        <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div role="tablist" aria-label="Election" className="flex flex-wrap gap-x-6 gap-y-1">
          {(day?.elections ?? []).map((tab) => {
            const on = tab.id === electionId;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={on}
                onClick={() => onPick(tab.id)}
                className={cn(
                  "min-h-11 whitespace-nowrap border-b-[3px] px-0.5 text-base",
                  on ? "border-sr-head font-extrabold text-sr-head" : "border-transparent font-semibold text-ink-muted",
                )}
              >
                {tab.type_label}
              </button>
            );
          })}
        </div>
        {check && electionId ? <CheckButton check={check} electionId={electionId} onChecked={onChecked} /> : null}
        </div>
      </div>
    </div>
  );
}

function CheckButton({ check, electionId, onChecked }: { check: Check; electionId: string; onChecked: (c: Check) => void }) {
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const press = async () => {
    setBusy(true);
    setSaid(null);
    try {
      const r = await api<{ outcome: string; message: string; check: Check }>("/inec-comparison/check", {
        method: "POST",
        json: checkBody(check, electionId),
      });
      onChecked(r.check);
      setSaid(r.message);
    } catch (e) {
      setSaid(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  const off = busy || !check.can_press;
  return (
    <div className="ml-auto flex max-w-[360px] flex-col items-start gap-1.5 text-left">
      <button
        type="button"
        onClick={press}
        disabled={off}
        className={cn(
          "min-h-12 rounded-[10px] border-[1.5px] px-5 text-[15px] font-extrabold",
          off ? "cursor-default border-line bg-surface-sunken text-ink-muted" : "border-sr-head bg-surface text-sr-head hover:bg-surface-sunken",
        )}
      >
        {busy ? "Checking…" : checkButton(check)}
      </button>
      <div aria-live="polite" className="text-xs text-ink-muted">
        <span className="font-mono">{checkNote(check)}</span>
        {said && said !== check.reason ? <span className="block">{said}</span> : null}
      </div>
    </div>
  );
}

export function Footnote({ text }: { text: string }) {
  return <p className="m-0 max-w-[820px] text-[13px] leading-relaxed text-ink-muted">{text}</p>;
}
