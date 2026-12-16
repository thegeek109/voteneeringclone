"use client";

import Link from "next/link";
import { useState } from "react";
import { cn } from "@/lib/cn";
import {
  badge,
  barLabel,
  fmt,
  gapsTitle,
  groupByState,
  matchShare,
  PART_OF_LGA,
  routeFor,
  sortAreas,
  sortNote,
  sortUnits,
  standsOut,
  STATUSES,
  STATUS_LABEL,
  STATUS_NOTE,
  STATUS_TOKEN,
  voteBars,
  withQuery,
  type AreaAnswer,
  type AreaChild,
  type MutedArea,
  type Sort,
  type Status,
  type UnitRow,
} from "@/lib/inec-comparison/comparison";
import { CARD, Footnote, H2, StatusBar, StatusPill } from "./parts";

const ARROW = (
  <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
    <path d="M5 2l5 5-5 5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);

export function AreaBody({
  a,
  election,
  show,
  onShow,
}: {
  a: AreaAnswer;
  election: string | null;
  show: Status | null;
  onShow: (s: Status | null) => void;
}) {
  const [sort, setSort] = useState<Sort>("attention");
  const isWard = a.child_level === "polling_unit";
  return (
    <>
      <Summary a={a} show={show} onShow={onShow} />
      <div className="flex flex-wrap items-start gap-5">
        <section aria-label={a.child_title} className={cn("min-w-0 flex-[2_1_620px]", isWard && cn(CARD, "overflow-hidden"))}>
          <div className={cn("flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1", isWard ? "px-5 pb-3 pt-[18px]" : "pb-3")}>
            <h2 className={cn(H2, "text-[22px]")}>{a.child_title}</h2>
            {isWard ? (
              <span className="text-[13px] text-ink-muted">{sortNote(show)}</span>
            ) : (
              <div role="group" aria-label="Order" className="flex gap-1.5">
                {(
                  [
                    ["attention", "Needs attention first"],
                    ["az", "A to Z"],
                  ] as const
                ).map(([id, label]) => (
                  <button
                    key={id}
                    type="button"
                    aria-pressed={sort === id}
                    onClick={() => setSort(id)}
                    className={cn(
                      "min-h-11 rounded-full border-[1.5px] px-3.5 text-[13px] font-extrabold",
                      sort === id ? "border-sr-head bg-sr-head text-surface" : "border-line text-ink",
                    )}
                  >
                    {label}
                  </button>
                ))}
              </div>
            )}
          </div>
          {isWard ? (
            <UnitTable rows={a.children as UnitRow[]} election={election} show={show} />
          ) : (
            <AreaCards a={a} sort={sort} election={election} show={show} />
          )}
        </section>
        <aside className="flex min-w-0 flex-[1_1_340px] flex-col gap-5">
          <Votes a={a} />
          <Gaps a={a} election={election} show={show} />
        </aside>
      </div>
      <Footnote text={a.notice} />
    </>
  );
}

function Summary({ a, show, onShow }: { a: AreaAnswer; show: Status | null; onShow: (s: Status | null) => void }) {
  const c = a.counts;
  return (
    <section aria-label="How the two sources compare" className="flex flex-col gap-3.5">
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1.5">
        <span className="font-display text-5xl font-extrabold leading-none text-sr-head">{matchShare(c)}</span>
        <span className="text-[17px] font-bold">of compared polling units match</span>
        <span className="font-mono text-[13px] text-ink-muted">
          {fmt(c.compared)} of {fmt(c.units)} polling units have both an agent result and an INEC result.
        </span>
      </div>
      <StatusBar counts={c} picked={show} label={barLabel(c)} thick />
      <div role="group" aria-label="Filter by status" className={cn(CARD, "flex flex-wrap overflow-hidden rounded-[10px]")}>
        {STATUSES.map((s, i) => {
          const on = show === s;
          return (
            <button
              key={s}
              type="button"
              aria-pressed={on}
              onClick={() => onShow(on ? null : s)}
              className={cn(
                "flex min-h-24 flex-[1_1_200px] flex-col gap-1 px-[18px] py-4 text-left text-ink",
                i > 0 && "border-l border-line",
                on ? "bg-surface-sunken shadow-[inset_0_-3px_0_var(--sr-accent)]" : "hover:bg-surface-sunken",
              )}
            >
              <span className="flex items-center gap-2 text-[13px] font-bold text-ink-muted">
                <span aria-hidden="true" className={cn("size-3 rounded-[3px]", STATUS_TOKEN[s].bar)} />
                {STATUS_LABEL[s]}
              </span>
              <span className="font-mono text-[26px] font-semibold">{fmt(c[s])}</span>
              <span className="text-xs leading-snug text-ink-muted">{STATUS_NOTE[s]}</span>
            </button>
          );
        })}
      </div>
    </section>
  );
}

/**
 * The child areas' cards. Districts and constituencies are grouped under their
 * state at Nigeria and zone level; areas the election holds here with nothing
 * to count (left out, no election on this day) are listed and never counted.
 */
function AreaCards({ a, sort, election, show }: { a: AreaAnswer; sort: Sort; election: string | null; show: Status | null }) {
  const groups = groupByState(sortAreas(a.children as AreaChild[], sort, show));
  const grouped = groups[0]?.state !== null;
  const mutedFor = (state: string | null) => (grouped ? a.left_out.filter((m) => m.state_name === state) : a.left_out);
  const loose = grouped ? a.left_out.filter((m) => !groups.some((g) => g.state === m.state_name)) : [];
  return (
    <div className="flex flex-col gap-4">
      {a.children.length === 0 && a.left_out.length === 0 ? (
        <p className="m-0 text-[15px] text-ink-muted">Nothing here votes in this election.</p>
      ) : null}
      {groups.map((g) => (
        <div key={g.state ?? "all"} className="flex flex-col gap-2.5">
          {g.state ? <h3 className="m-0 text-[13px] font-bold uppercase tracking-[0.6px] text-ink-muted">{g.state}</h3> : null}
          <div className="grid grid-cols-[repeat(auto-fill,minmax(250px,1fr))] gap-3.5">
            {g.rows.map((ch) => (
              <AreaCard key={ch.code} ch={ch} election={election} show={show} />
            ))}
            {mutedFor(g.state).map((m) => (
              <MutedCard key={`${m.state_name ?? ""}:${m.name}`} m={m} />
            ))}
          </div>
        </div>
      ))}
      {loose.length ? (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(250px,1fr))] gap-3.5">
          {loose.map((m) => (
            <MutedCard key={`${m.state_name ?? ""}:${m.name}`} m={m} withState />
          ))}
        </div>
      ) : null}
      {a.not_contested.length ? (
        <p className="m-0 text-[14px] text-ink-muted">
          No election of this kind on this day in:{" "}
          {a.not_contested.map((m, i) => (
            <span key={m.name} title={m.reason}>
              {i > 0 ? ", " : ""}
              {m.name}
            </span>
          ))}
          . Their polling units are not counted here.
        </p>
      ) : null}
    </div>
  );
}

function MutedCard({ m, withState = false }: { m: MutedArea; withState?: boolean }) {
  return (
    <div className="flex min-w-0 flex-col gap-2 rounded-xl border-[1.5px] border-dashed border-line bg-surface-sunken p-4">
      <span className="flex items-start justify-between gap-2">
        <span className="text-[17px] font-extrabold leading-tight text-ink-muted">
          {m.name}
          {withState && m.state_name ? <span className="block text-[13px] font-semibold">{m.state_name}</span> : null}
        </span>
        <span className="flex-none whitespace-nowrap rounded-full bg-surface px-2.5 py-1 text-xs font-extrabold text-ink-muted">Left out</span>
      </span>
      <span className="text-[13px] text-ink-muted">{m.reason}. Not counted here.</span>
    </div>
  );
}

function AreaCard({ ch, election, show }: { ch: AreaChild; election: string | null; show: Status | null }) {
  const c = ch.counts;
  const b = badge(c);
  const sub = ch.partial ? `${ch.sub} · ${PART_OF_LGA}` : ch.sub;
  return (
    <Link
      href={withQuery(routeFor(ch.level, ch.code, ch.within), { election, show })}
      aria-label={`${ch.name}${ch.partial ? `, ${PART_OF_LGA}` : ""}: ${fmt(c.differs)} differ, ${fmt(c.waiting)} waiting for INEC, ${fmt(c.no_agent)} no agent result, ${fmt(c.compared)} of ${fmt(c.units)} compared`}
      className={cn(
        "flex flex-col gap-3 rounded-xl border-[1.5px] bg-surface p-4 text-ink no-underline transition-shadow hover:shadow-md",
        standsOut(c) ? "border-cmp-differs" : "border-line",
      )}
    >
      <span className="flex w-full items-start gap-2.5">
        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="text-[17px] font-extrabold leading-tight">{ch.name}</span>
          <span className="text-[13px] text-ink-muted">{sub}</span>
        </span>
        <span className={cn("flex-none whitespace-nowrap rounded-full px-2.5 py-1 text-xs font-extrabold", STATUS_TOKEN[b.tone].badgeBg, STATUS_TOKEN[b.tone].badgeFg)}>
          {b.text}
        </span>
      </span>
      <span className="flex w-full flex-col gap-1.5">
        <span className="flex justify-between gap-2 text-[13px]">
          <span className="text-ink-muted">Compared</span>
          <span>
            <span className="font-mono font-semibold">{fmt(c.compared)}</span> <span className="text-ink-muted">of</span>{" "}
            <span className="font-mono">{fmt(c.units)}</span>
          </span>
        </span>
        <StatusBar counts={c} picked={show} />
      </span>
      {/* The arrow stays at the right of the chips; only the chips wrap. */}
      <span className="flex w-full items-center gap-2">
        <span className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
        {c.waiting > 0 ? (
          <span className={cn("whitespace-nowrap rounded-md px-2 py-0.5 text-xs font-bold", STATUS_TOKEN.waiting.badgeBg, STATUS_TOKEN.waiting.badgeFg)}>
            <span className="font-mono">{fmt(c.waiting)}</span> waiting for INEC
          </span>
        ) : null}
        {c.no_agent > 0 ? (
          <span className={cn("whitespace-nowrap rounded-md px-2 py-0.5 text-xs font-bold", STATUS_TOKEN.no_agent.badgeBg, STATUS_TOKEN.no_agent.badgeFg)}>
            <span className="font-mono">{fmt(c.no_agent)}</span> no agent result
          </span>
        ) : null}
        </span>
        <span aria-hidden="true" className="inline-flex size-8 flex-none items-center justify-center rounded-lg border border-line text-sr-head">
          {ARROW}
        </span>
      </span>
    </Link>
  );
}

function UnitTable({ rows, election, show }: { rows: UnitRow[]; election: string | null; show: Status | null }) {
  const shown = sortUnits(rows, show);
  if (shown.length === 0) {
    return (
      <p className="m-0 border-t border-line px-5 py-7 text-[15px] text-ink-muted">
        No polling units in this ward have that status. Choose another status above, or select it again to see all units.
      </p>
    );
  }
  return (
    <div className="overflow-x-auto border-t border-line">
      <table className="w-full min-w-[620px] border-collapse text-left">
        <caption className="sr-only">Polling units in this ward, agent-reported and INEC (IReV) total valid votes</caption>
        <thead>
          <tr className="bg-surface-sunken text-xs font-bold text-ink-muted">
            <th scope="col" className="px-5 py-2.5 font-bold">Polling unit</th>
            <th scope="col" className="px-2 py-2.5 font-bold">Place</th>
            <th scope="col" className="px-2 py-2.5 text-right font-bold">Agent</th>
            <th scope="col" className="px-2 py-2.5 text-right font-bold">INEC</th>
            <th scope="col" className="px-2 py-2.5 font-bold">Status</th>
            <th scope="col" className="w-10 px-5 py-2.5"><span className="sr-only">Open</span></th>
          </tr>
        </thead>
        <tbody>
          {shown.map((r) => {
            const href = withQuery(routeFor("polling_unit", r.code), { election, show });
            return (
              <tr key={r.code} className="border-b border-line hover:bg-surface-sunken">
                <td className="px-5 py-2">
                  <Link href={href} className="flex min-h-11 items-center font-mono text-sm font-medium text-sr-head underline-offset-2 hover:underline">
                    {r.code}
                  </Link>
                </td>
                <td className="px-2 py-2 text-sm">{r.name}</td>
                <td className="px-2 py-2 text-right font-mono text-sm">{fmt(r.agent_valid)}</td>
                <td className="px-2 py-2 text-right font-mono text-sm">{fmt(r.inec_valid)}</td>
                <td className="px-2 py-2">
                  <StatusPill status={r.status} />
                </td>
                <td className="px-5 py-2 text-ink-muted">
                  <Link href={href} aria-label={`Open ${r.code}, ${STATUS_LABEL[r.status]}`} className="inline-flex min-h-11 min-w-11 items-center justify-center">
                    {ARROW}
                  </Link>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Votes({ a }: { a: AreaAnswer }) {
  const bars = voteBars(a.votes.parties);
  return (
    <section aria-label="Votes in the compared units" className={cn(CARD, "flex flex-col gap-3.5 px-5 py-[18px]")}>
      <div>
        <h2 className={H2}>Votes in the compared units</h2>
        <div className="mt-1 font-mono text-xs text-ink-muted">{fmt(a.votes.units)} units that both sources have</div>
      </div>
      <div className="flex gap-4 text-xs text-ink-muted">
        <span className="flex items-center gap-1.5">
          <span aria-hidden="true" className="h-2 w-[18px] rounded-sm bg-ink-muted" />
          Agent-reported
        </span>
        <span className="flex items-center gap-1.5">
          <span aria-hidden="true" className="h-2 w-[18px] rounded-sm border-[1.5px] border-ink-muted" />
          INEC (IReV)
        </span>
      </div>
      {a.votes.units === 0 ? (
        <p className="m-0 text-sm text-ink-muted">No unit here has both an agent result and INEC’s figures yet.</p>
      ) : (
        <div className="flex flex-col gap-3.5">
          {bars.map((v, i) => (
            <div key={v.code} className="flex flex-col gap-1">
              <div className="flex items-baseline justify-between gap-2">
                <span className="text-sm font-extrabold">{v.name}</span>
                <span className={cn("font-mono text-[13px] font-semibold", v.difference ? "text-cmp-differs-fg" : "text-ink-muted")}>{v.delta}</span>
              </div>
              <div className="flex items-center gap-2.5">
                <span className="h-2 flex-1 rounded-sm bg-surface-sunken">
                  <span className={cn("block h-full rounded-sm", partyBg(v.code, i))} style={{ width: v.agentWidth }} />
                </span>
                <span className="w-[78px] text-right font-mono text-[13px]">
                  <span className="sr-only">Agent-reported </span>
                  {fmt(v.agent)}
                </span>
              </div>
              <div className="flex items-center gap-2.5">
                <span className="h-2 flex-1 rounded-sm bg-surface-sunken">
                  <span className={cn("block h-full rounded-sm border-[1.5px] bg-surface", partyBorder(v.code, i))} style={{ width: v.inecWidth }} />
                </span>
                <span className="w-[78px] text-right font-mono text-[13px]">
                  <span className="sr-only">INEC (IReV) </span>
                  {fmt(v.inec)}
                </span>
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

const PARTY_BG: Record<string, string> = {
  PDP: "bg-party-pdp", APC: "bg-party-apc", ADC: "bg-party-adc", LP: "bg-party-lp", NDC: "bg-party-ndc", OTHERS: "bg-party-others",
};
const PARTY_BORDER: Record<string, string> = {
  PDP: "border-party-pdp", APC: "border-party-apc", ADC: "border-party-adc", LP: "border-party-lp", NDC: "border-party-ndc", OTHERS: "border-party-others",
};
const EXTRA_BG = ["bg-party-extra-0", "bg-party-extra-1", "bg-party-extra-2", "bg-party-extra-3"];
const EXTRA_BORDER = ["border-party-extra-0", "border-party-extra-1", "border-party-extra-2", "border-party-extra-3"];

function partyBg(code: string, i: number): string {
  return PARTY_BG[code] ?? EXTRA_BG[i % EXTRA_BG.length];
}
function partyBorder(code: string, i: number): string {
  return PARTY_BORDER[code] ?? EXTRA_BORDER[i % EXTRA_BORDER.length];
}

function Gaps({ a, election, show }: { a: AreaAnswer; election: string | null; show: Status | null }) {
  if (a.gaps.length === 0) return null;
  const title = gapsTitle(a);
  return (
    <section aria-label="Needs a look" className={cn(CARD, "overflow-hidden")}>
      <h2 className={cn(H2, "px-5 pb-3 pt-[18px]")}>{title}</h2>
      <ul className="m-0 list-none border-t border-line p-0">
        {a.gaps.map((g) => (
          <li key={g.code} className="border-b border-line last:border-b-0">
            <Link
              href={withQuery(routeFor(g.level as never, g.code), { election, show })}
              className="flex min-h-[60px] flex-col justify-center gap-0.5 px-5 py-2.5 text-ink no-underline hover:bg-surface-sunken"
            >
              <span className={cn("text-[15px] font-extrabold text-sr-head", g.level === "polling_unit" && "font-mono")}>
                {g.level === "polling_unit" ? g.code : g.name}
              </span>
              <span className="text-[13px] text-ink-muted">{g.text}</span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
