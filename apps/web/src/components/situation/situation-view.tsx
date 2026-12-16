"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { useElectionDays } from "@/components/election-picker";
import { TestBadge } from "@/components/test-election";
import { useTopStatus } from "@/components/room-frame";
import { Notice } from "@/components/ui";
import { cn } from "@/lib/cn";
import { resultsHref, type ResultsDay } from "@/lib/results/national";
import { usePolled } from "@/lib/results/use-summary";
import {
  areaStatus,
  dayText,
  fmt,
  heroOf,
  lagosClock,
  metricPct,
  pct,
  situationPath,
  sortBehind,
  stateHref,
  wallHref,
  type AreaRow,
  type Metric,
  type Situation,
} from "@/lib/situation/situation";
import { hasShape, MapKey, NigeriaMap } from "./nigeria-map";
import { AttentionList, DotMatrix, PartyBars, PartyChartView, StageSwitch, TimeBars, UpdatedLine } from "./parts";

export const REFRESH_MS = 15_000;

/** The Overview (no state) or a State page: one call to GET /situation, every 15 seconds. */
export function SituationView({ stateCode }: { stateCode?: string }) {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const asked = params.get("election");
  const days = useElectionDays(asked);
  const electionId = days.tab?.id ?? asked;
  const ready = days.days !== null || days.error !== null;
  const polled = usePolled<Situation>(ready ? situationPath(electionId, stateCode) : null, undefined, REFRESH_MS);
  const s = polled.data;
  useTopStatus(s ? { phase: s.phase.label, clock: lagosClock(s.now) } : null);

  const pick = (id: string) => {
    const q = new URLSearchParams(params.toString());
    q.set("election", id);
    router.replace(`${pathname}?${q}`, { scroll: false });
  };

  return (
    <>
      <Heading s={s} days={days.days} day={days.day} electionId={electionId} stateCode={stateCode} onPick={pick} />
      {polled.error && !s ? <Notice tone="error">Could not load the situation: {polled.error}</Notice> : null}
      {!s && !polled.error ? <p role="status" className="m-0 text-sr-muted">Loading the situation…</p> : null}
      {s ? <Body s={s} stateCode={stateCode} error={polled.error} /> : null}
    </>
  );
}

function Heading({
  s,
  days,
  day,
  electionId,
  stateCode,
  onPick,
}: {
  s: Situation | null;
  days: ResultsDay[] | null;
  day: ResultsDay | null;
  electionId: string | null;
  stateCode?: string;
  onPick: (id: string) => void;
}) {
  const place = s?.area.name ?? (stateCode ? "" : "Nigeria");
  const date = s ? dayText(s.election.date) : day ? dayText(day.date) : "";
  const shownDays = (days ?? []).filter((d) => d.id !== null).slice(0, 4);
  return (
    <div className="flex flex-col gap-3">
      {stateCode ? (
        <nav aria-label="You are here" className="text-sm">
          <Link href={`/room/overview${electionId ? `?election=${electionId}` : ""}`} className="font-bold text-sr-link underline-offset-2 hover:underline">
            Nigeria
          </Link>
          <span className="text-sr-muted"> › {place}</span>
        </nav>
      ) : null}
      <div className="flex flex-wrap items-end gap-x-9 gap-y-3">
        <div className="flex flex-col gap-1">
          <h1 className="m-0 flex flex-wrap items-center gap-3 text-[30px] font-extrabold text-sr-head">
            {s?.election.is_test || day?.is_test ? <TestBadge className="text-[14px]" /> : null}
            <span>
              {place}
              {date ? `, ${date}` : ""}
            </span>
          </h1>
          <div className="text-sm text-sr-muted">{day?.label.split(" · ")[0] ?? ""}</div>
        </div>
        <div role="tablist" aria-label="Election" className="flex flex-1 flex-wrap gap-x-6 gap-y-1">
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
                  "flex min-h-11 items-baseline gap-2 border-b-[3px] px-0.5 text-base",
                  on ? "border-sr-seg-on font-extrabold text-sr-head" : "border-transparent font-semibold text-sr-muted",
                )}
              >
                {tab.is_test ? <TestBadge className="self-center" /> : null}
                {tab.type_label}
                <span className="text-[13px] font-medium text-sr-muted">{tab.seat_label}</span>
              </button>
            );
          })}
        </div>
        {shownDays.length > 1 ? (
          <div role="group" aria-label="Election day" className="flex overflow-hidden rounded-lg border border-sr-line">
            {shownDays.map((d) => {
              const on = d.id === day?.id;
              return (
                <button
                  key={d.id}
                  type="button"
                  aria-pressed={on}
                  onClick={() => d.elections[0] && onPick(d.elections[0].id)}
                  className={cn("min-h-11 px-3.5 text-sm font-bold", on ? "bg-sr-seg-on text-sr-seg-on-ink" : "text-sr-ink")}
                >
                  {d.is_test ? "TEST " : ""}
                  {dayText(d.date).split(" ").slice(0, 3).join(" ")}
                </button>
              );
            })}
          </div>
        ) : null}
      </div>
    </div>
  );
}

function Body({ s, stateCode, error }: { s: Situation; stateCode?: string; error: string | null }) {
  const evening = s.phase.evening;
  const [chosenMetric, setMetric] = useState<Metric | null>(null);
  const metric: Metric = evening ? (chosenMetric ?? "reported") : "arrived";
  const [asList, setAsList] = useState(false);
  const [picked, setPicked] = useState<string | null>(null);
  const hero = heroOf(s);
  const stages = evening ? s.stages.evening : s.stages.morning;
  const isState = s.area.level === "state";

  // Overview: the chosen state (default: the most polling units). State page: the state itself.
  const states = s.child_level === "state" ? s.children : [];
  const fallback = [...states].filter((r) => r.votes_here).sort((a, b) => b.counts.polling_units - a.counts.polling_units)[0];
  const selName = isState ? s.area.name : picked ?? fallback?.name ?? null;
  const selRow: AreaRow | null = isState
    ? { id: s.area.id ?? "", code: s.area.code ?? "", name: s.area.name, zone: s.area.zone, votes_here: true, counts: s.totals, href: null, behind: false }
    : states.find((r) => r.name === selName) ?? null;

  return (
    // Laptop: two columns (stage, LGAs, time chart, party chart | Needs attention).
    // Narrower: one column in the order Needs attention, stage, party chart, time chart
    // (the column wrappers are "contents" there, so their children take the order).
    <div className="flex flex-col gap-5 xl:flex-row xl:items-start">
      <div className="contents xl:flex xl:min-w-0 xl:flex-1 xl:flex-col xl:gap-4">
        <div className="order-2 flex flex-col gap-2 xl:order-none">
          <section aria-label={isState ? `${s.area.name} picture` : "National picture"} className="flex flex-wrap overflow-hidden rounded-2xl bg-sr-stage text-sr-stage-ink">
            <div className="flex max-w-full flex-[1_1_320px] flex-col gap-[22px] px-7 pb-6 pt-7">
              <div>
                <div className="font-display text-[72px] leading-[0.92] text-white sm:text-[104px]">{hero.value}</div>
                <div className="mt-2.5 text-lg font-bold leading-snug">{hero.line}</div>
                <div className="mt-1.5 font-mono text-[13px] text-sr-stage-muted">{hero.sub}</div>
              </div>
              <DotMatrix stages={stages} total={s.totals.polling_units} />
              <SelectedPanel s={s} row={selRow} isState={isState} stateCode={stateCode} />
            </div>
            <div className="flex min-w-0 flex-[999_1_440px] flex-col gap-2.5 px-5 py-5 lg:pl-1">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
                  <StageSwitch
                    label="Colour the map by"
                    options={evening ? [{ id: "arrived", label: "Agents arrived" }, { id: "reported", label: "Results in" }] : [{ id: "arrived", label: "Agents arrived" }]}
                    value={metric}
                    onPick={(m) => setMetric(m)}
                  />
                  {!isState ? (
                    <StageSwitch
                      label="Show the states as"
                      options={[
                        { id: "map", label: "Map" },
                        { id: "list", label: "View as list" },
                      ]}
                      value={asList ? "list" : "map"}
                      onPick={(v) => setAsList(v === "list")}
                      quiet
                    />
                  ) : null}
                </div>
                <MapKey metric={metric} />
              </div>
              {isState ? (
                hasShape(s.area.name) ? (
                  <NigeriaMap rows={[selRow!]} metric={metric} selected={null} asList={false} only={s.area.name} />
                ) : (
                  <p className="m-0 text-sm text-sr-stage-muted">No outline for this state.</p>
                )
              ) : (
                <NigeriaMap rows={states} metric={metric} selected={selName} onSelect={setPicked} asList={asList} />
              )}
            </div>
          </section>
          <UpdatedLine s={s} error={error} className="text-sr-muted" />
        </div>
        {isState ? (
          <div className="order-3 xl:order-none">
            <LgaTable s={s} metric={metric} />
          </div>
        ) : null}
        <div className="order-5 xl:order-none">
          <TimeBars t={s.timeline} />
        </div>
        <div className="order-4 xl:order-none xl:pt-3">
          <PartyChartView s={s} wide />
        </div>
      </div>
      <aside className="contents xl:flex xl:w-[380px] xl:flex-none xl:flex-col xl:gap-7">
        <div className="order-1 xl:order-none">
          <AttentionList items={s.attention} limit={ATTENTION_SHOWN} empty="Nothing needs attention right now." more={seeAll(s)} />
          {s.incidents ? <IncidentCount s={s} /> : null}
        </div>
        <p className="order-6 m-0 border-t border-sr-line pt-3.5 text-[13px] leading-normal text-sr-muted xl:order-none">
          {s.notice} Totals count each polling unit once.{" "}
          {!isState ? (
            <Link href={wallHref(s.election.id)} className="font-bold text-sr-link underline-offset-2 hover:underline">
              Open the wall screen
            </Link>
          ) : null}
        </p>
      </aside>
    </div>
  );
}

/** "Open incidents 23 · 4 critical", a link to the Incidents page (reported by agents, not verified). */
function IncidentCount({ s }: { s: Situation }) {
  const n = s.incidents!;
  return (
    <Link
      href={`/room/incidents?election=${s.election.id}${n.critical ? "&show=critical" : ""}`}
      className="mt-3 flex min-h-12 flex-col gap-0.5 rounded-[10px] border border-sr-line px-3.5 py-2.5 no-underline"
    >
      <span className="text-[13px] font-bold text-sr-muted">Open incidents</span>
      <span className="flex items-baseline gap-2.5">
        <span className={cn("font-mono text-[28px] font-semibold", n.critical ? "text-sr-alert" : "text-sr-ink")}>{fmt(n.open)}</span>
        <span className={cn("text-sm font-bold", n.critical ? "text-sr-alert" : "text-sr-muted")}>{fmt(n.critical)} critical</span>
      </span>
    </Link>
  );
}

/** "Needs attention" shows this many; the rest are a click away. */
const ATTENTION_SHOWN = 5;

/** "See all N": Escalations when any "act now" case is open, else the Review queue; and the other one. */
function seeAll(s: Situation): Array<{ label: string; href: string }> {
  const escalations = { label: "Escalations", href: `/room/legal?show=act_now&election=${s.election.id}` };
  const review = { label: "Review queue", href: `/room/flags?election=${s.election.id}` };
  const first = s.attention.some((a) => a.kind === "act_now") ? escalations : review;
  const other = first === escalations ? review : escalations;
  return [{ label: `See all ${s.attention.length} (${first.label})`, href: first.href }, other];
}

function SelectedPanel({ s, row, isState, stateCode }: { s: Situation; row: AreaRow | null; isState: boolean; stateCode?: string }) {
  const evening = s.phase.evening;
  if (!row) return null;
  const c = row.counts;
  const voting = row.votes_here && c.polling_units > 0;
  const hasVotes = evening && Object.values(c.votes).some((v) => v > 0);
  return (
    <div className="mt-auto border-t border-sr-stage-line pt-[18px]">
      <div className="flex items-baseline justify-between gap-2.5">
        <div className="font-display text-[26px]">{row.name}</div>
        {isState ? <div className="text-[13px] text-sr-stage-muted">State code {stateCode}</div> : null}
      </div>
      {row.zone ? <div className="mt-0.5 text-[14px] text-sr-stage-muted">{row.zone}</div> : null}
      {voting ? (
        <>
          <dl className="m-0 mt-3 grid grid-cols-3 gap-2.5">
            <Fig label="Units" value={fmt(c.polling_units)} />
            {evening ? (
              <>
                <Fig label="Results in" value={pct(c.reported, c.polling_units, 1)} />
                <Fig label="Approved" value={pct(c.checked, c.polling_units, 1)} />
              </>
            ) : (
              <>
                <Fig label="Agents arrived" value={pct(c.arrived, c.polling_units, 1)} />
                <Fig label="Voting started" value={pct(c.voting, c.polling_units, 1)} />
              </>
            )}
          </dl>
          {hasVotes ? <PartyBars s={s} votes={c.votes} /> : null}
          {!isState ? (
            <Link
              href={stateHref(row.code, s.election.id)}
              className="mt-3.5 flex min-h-12 items-center justify-between rounded-[10px] bg-sr-accent px-3.5 text-[15px] font-extrabold text-sr-on-accent no-underline"
            >
              Open {row.name}
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M5 12h14M13 6l6 6-6 6" />
              </svg>
            </Link>
          ) : null}
        </>
      ) : (
        <p className="m-0 mt-2.5 text-sm text-sr-stage-muted">This state does not vote in this election.</p>
      )}
    </div>
  );
}

function Fig({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs text-sr-stage-muted">{label}</dt>
      <dd className="m-0 mt-0.5 font-mono text-lg font-semibold">{value}</dd>
    </div>
  );
}

/** The state's local governments, furthest behind first; each opens its wards on Results. */
function LgaTable({ s, metric }: { s: Situation; metric: Metric }) {
  const rows = sortBehind(s.children, metric);
  const evening = s.phase.evening;
  const ref = s.national ? metricPct(s.national, metric) : null;
  return (
    <section aria-label="Local governments" className="flex flex-col gap-2.5">
      <div className="flex flex-wrap items-baseline justify-between gap-2 border-b-2 border-sr-head pb-2.5">
        <h2 className="m-0 text-xl font-extrabold text-sr-head">Local governments</h2>
        <span className="text-[13px] text-sr-muted">
          Furthest behind first{ref != null ? ` · Nigeria is at ${Math.round(ref)}%` : ""}
        </span>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[640px] border-collapse text-sm">
          <caption className="sr-only">Local governments in {s.area.name}, furthest behind first. Agent-reported.</caption>
          <thead>
            <tr className="text-left text-xs text-sr-muted">
              <th scope="col" className="py-2 pr-3 font-bold">Local government</th>
              <th scope="col" className="px-3 py-2 text-right font-bold">Units</th>
              <th scope="col" className="px-3 py-2 text-right font-bold">Agents arrived</th>
              {evening ? <th scope="col" className="px-3 py-2 text-right font-bold">Results in</th> : <th scope="col" className="px-3 py-2 text-right font-bold">Voting started</th>}
              {evening ? <th scope="col" className="px-3 py-2 text-right font-bold">Flagged</th> : null}
              <th scope="col" className="px-3 py-2 font-bold">Status</th>
              <th scope="col" className="py-2 pl-3"><span className="sr-only">Open</span></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const st = areaStatus(r, metric);
              return (
                <tr key={r.id} className="border-t border-sr-line">
                  <th scope="row" className="py-2 pr-3 text-left font-bold">{r.name}</th>
                  <td className="px-3 py-2 text-right font-mono">{fmt(r.counts.polling_units)}</td>
                  <td className="px-3 py-2 text-right font-mono">{pct(r.counts.arrived, r.counts.polling_units)}</td>
                  <td className="px-3 py-2 text-right font-mono">
                    {evening ? pct(r.counts.reported, r.counts.polling_units) : pct(r.counts.voting, r.counts.polling_units)}
                  </td>
                  {evening ? <td className="px-3 py-2 text-right font-mono">{fmt(r.counts.flagged)}</td> : null}
                  <td className="px-3 py-2">
                    <span className={cn("font-bold", st.tone === "warn" && "text-sr-tag-warn")}>{st.label}</span>
                  </td>
                  <td className="py-1 pl-3 text-right">
                    <Link
                      href={resultsHref(s.election.id, r.results_within ?? [])}
                      className="inline-flex min-h-11 items-center font-extrabold text-sr-link underline-offset-2 hover:underline"
                    >
                      Wards<span className="sr-only"> of {r.name}</span>
                    </Link>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
