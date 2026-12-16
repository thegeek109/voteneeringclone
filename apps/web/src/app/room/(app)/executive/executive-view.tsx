"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Notice } from "@/components/ui";
import {
  ARCHIVO,
  BottomBar,
  CARD,
  DivergingBar,
  H2,
  IncidentRow,
  LiveBadge,
  MONO,
  PILL,
  PhoneSignOut,
  ShareBar,
  Sidebar,
  SUB,
  TestBadge,
  TrendChart,
  usePoll,
  type NavItem,
} from "@/components/executive/exec-ui";
import { api, ApiError } from "@/lib/api/client";
import {
  EXEC_LEADERSHIP,
  FIGURES_NOTE,
  POLL_MS,
  SNAPSHOT_AFTER_MS,
  count,
  divergingBars,
  isNew,
  lagosTime,
  leadLine,
  loadSnapshot,
  longDate,
  marginPill,
  newSince,
  noteArrivals,
  percent,
  raceHref,
  raceQuery,
  saveSnapshot,
  shortDate,
  sinceLastLooked,
  snapshotKey,
  takeSnapshot,
  testLabel,
  twoPartyShare,
  type Change,
  type ExecDashboard,
  type ExecFeed,
  type ExecRace,
  type ExecView,
  type Severity,
  type Snapshot,
} from "@/lib/executive/executive";
import { useMe } from "../room-session";

type Tab = "overview" | "areas" | "incidents" | "inec";
const TABS: Array<{ key: Exclude<Tab, "inec">; label: string }> = [
  { key: "overview", label: "Overview" },
  { key: "areas", label: "Areas" },
  { key: "incidents", label: "Incidents" },
];

const CHANGE_TONE: Record<Change["tone"], { bg: string; fg: string }> = {
  good: { bg: "#e3f3e9", fg: "#0a5a30" },
  bad: { bg: "#fde8e8", fg: "#b42318" },
  watch: { bg: "#fef3c7", fg: "#8a4b00" },
};
const OURS = { background: "#e3f3e9", color: "#0a5a30" };
const THEIRS = { background: "#eeede8", color: "#4a5568" };

/**
 * The candidate view (spec 8.24, approved design "Candidate dashboard"): one
 * race at a time, phone first, the desktop layout from 1024 px. Approved
 * results only; asks again every 10 seconds while the tab is visible.
 */
export function ExecutiveView() {
  const me = useMe();
  const router = useRouter();
  const params = useSearchParams();
  const query = raceQuery(params.get("election"), params.get("area"));
  const [data, setData] = useState<ExecDashboard | null>(null);
  const [feed, setFeed] = useState<ExecFeed | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("overview");
  const [now, setNow] = useState(() => Date.now());
  const seen = useRef<Map<string, number> | null>(null);
  const [arrivals, setArrivals] = useState<Map<string, number>>(new Map());
  // "Since you last looked": the snapshot from the last visit, read once per race.
  const [before, setBefore] = useState<{ key: string; snap: Snapshot | null } | null>(null);
  const beforeKey = useRef<string | null>(null);

  const load = useCallback(() => {
    api<ExecDashboard>(`/exec/dashboard${query}`)
      .then((d) => {
        const shown = d.view ? snapshotKey(me.id, d.view.race) : null;
        if (shown && beforeKey.current !== shown) {
          beforeKey.current = shown;
          setBefore({ key: shown, snap: loadSnapshot(window.localStorage, shown) });
        }
        setData(d);
        setError(null);
      })
      .catch((e) => setError(e instanceof ApiError ? e.message : String(e)));
    api<ExecFeed>(`/exec/incidents${query}`)
      .then((f) => {
        const t = Date.now();
        const marked = noteArrivals(seen.current, f.items, t);
        seen.current = marked;
        setArrivals(marked);
        setFeed(f);
        setNow(t);
      })
      .catch(() => undefined); // the figures' request reports the error
  }, [query, me.id]);
  usePoll(load, POLL_MS, query);

  const view = data?.view ?? null;
  const race = view?.race ?? null;
  const key = race ? snapshotKey(me.id, race) : null;

  const current = useMemo(() => (view ? takeSnapshot(view, feed, now) : null), [view, feed, now]);
  const latest = useRef<{ key: string | null; snap: Snapshot | null }>({ key: null, snap: null });
  useEffect(() => {
    latest.current = { key, snap: current };
  }, [key, current]);
  useEffect(() => {
    // Saved when the page is left, or after a minute on screen.
    const save = () => {
      if (latest.current.key) saveSnapshot(window.localStorage, latest.current.key, latest.current.snap);
    };
    const timer = setTimeout(save, SNAPSHOT_AFTER_MS);
    const onHide = () => {
      if (document.hidden) save();
    };
    window.addEventListener("pagehide", save);
    document.addEventListener("visibilitychange", onHide);
    return () => {
      clearTimeout(timer);
      save();
      window.removeEventListener("pagehide", save);
      document.removeEventListener("visibilitychange", onHide);
    };
  }, [key]);
  const prior = before?.key === key ? before.snap : null;
  const changes = sinceLastLooked(prior, current, feed, view?.lead?.rival ?? null);
  const fresh = feed ? newSince(feed.items, prior) : 0;

  if (error && !data) {
    return (
      <div className="flex flex-col gap-3 p-4">
        <Notice tone="error">{error}</Notice>
        <PhoneSignOut always />
      </div>
    );
  }
  if (!data) return <p role="status" className="p-4 text-[15px] text-[#5b6576]">Loading…</p>;

  const pick = (r: ExecRace) => router.push(raceHref(r));
  const scrollTo = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
  const newBadge = fresh ? <span className={`${MONO} rounded-full bg-[#c53030] px-2 py-px text-[11px] text-white`}>{fresh} new</span> : null;
  const sideItems: NavItem[] = [
    { key: "race", label: "My race", onClick: () => window.scrollTo({ top: 0, behavior: "smooth" }) },
    { key: "areas", label: view?.child_title ?? "Local governments", onClick: () => scrollTo("d-areas") },
    { key: "incidents", label: "Incidents", onClick: () => scrollTo("d-inc"), badge: newBadge },
    { key: "inec", label: "INEC check", onClick: () => scrollTo("d-areas") },
    ...(data.leadership ? [{ key: "all", label: "All races", href: EXEC_LEADERSHIP }] : []),
  ];
  const bottomItems: NavItem[] = [
    { key: "overview", label: "My race", onClick: () => setTab("overview") },
    { key: "areas", label: "Areas", onClick: () => setTab("areas") },
    { key: "incidents", label: "Incidents", onClick: () => setTab("incidents") },
    { key: "inec", label: "INEC check", onClick: () => setTab("inec") },
  ];

  return (
    <div className="flex min-h-screen">
      <Sidebar
        active="race"
        card={race ? <RaceSwitcher races={data.races} race={race} onPick={pick} wide /> : null}
        items={sideItems}
      />
      <div className="flex min-w-0 flex-1 flex-col">
        {error ? (
          <div className="px-4 pt-3">
            <Notice tone="warning">Could not refresh: {error}</Notice>
          </div>
        ) : null}
        {!view ? (
          <Nothing scope={data.scope} leadership={data.leadership} />
        ) : (
          <>
            {/* Phone */}
            <div className="flex flex-col lg:hidden" data-layout="phone">
              <PhoneHeader data={data} view={view} onPick={pick} />
              <nav aria-label="Sections" className="sticky top-0 z-[2] bg-[#f5f4f0] px-3.5 pb-2.5 pt-3.5">
                <div role="tablist" className="grid grid-cols-3 rounded-[14px] bg-[#ebe8df] p-1">
                  {TABS.map((t) => {
                    const on = tab === t.key;
                    return (
                      <button
                        key={t.key}
                        role="tab"
                        type="button"
                        aria-selected={on}
                        onClick={() => setTab(t.key)}
                        className={`min-h-11 rounded-[10px] text-center text-[13px] ${on ? "bg-white font-extrabold shadow-[0_1px_3px_rgba(14,23,38,.1)]" : "font-bold text-[#5b6576]"}`}
                      >
                        {t.label}
                        {t.key === "incidents" && fresh ? (
                          <span className={`${MONO} ml-1 rounded-full bg-[#c53030] px-1.5 py-px text-[10px] text-white`}>{fresh} new</span>
                        ) : null}
                      </button>
                    );
                  })}
                </div>
              </nav>
              <main id="main-content" className="flex flex-col gap-3.5 px-3.5 pb-5 pt-1">
                {tab === "overview" ? (
                  <>
                    <SinceCard changes={changes} at={prior?.at ?? null} />
                    <LeadCard view={view} width={330} height={170} />
                    <AreasCard view={view} limit={6} onMore={() => setTab("areas")} />
                    <IncidentsCard feed={feed} arrivals={arrivals} now={now} limit={3} onMore={() => setTab("incidents")} />
                  </>
                ) : tab === "areas" ? (
                  <AreasCard view={view} />
                ) : tab === "incidents" ? (
                  <IncidentsCard feed={feed} arrivals={arrivals} now={now} chips />
                ) : (
                  <InecCard view={view} />
                )}
                <PhoneSignOut />
              </main>
              <BottomBar active={tab} items={bottomItems} />
            </div>

            {/* Desktop, 1024 px and up */}
            <main className="hidden flex-col gap-5 px-8 pb-10 pt-6 lg:flex" data-layout="desk">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-col gap-0.5">
                  <h1 className="m-0 flex items-center gap-3 text-[32px] font-black tracking-[-0.03em]" style={ARCHIVO}>
                    {view.view_name} {view.race.type_label}
                    {view.race.is_test ? <TestBadge /> : null}
                  </h1>
                  <span className={SUB}>
                    {longDate(view.race.date)} · counting in progress
                    {!view.whole_race ? ` · part of ${view.race.area_name}` : ""}
                  </span>
                </div>
                <LiveBadge at={data.updated_at} />
              </div>
              <DeskHero view={view} />
              <div className="grid grid-cols-[minmax(0,1fr)_380px] items-start gap-5">
                <div className="flex min-w-0 flex-col gap-5">
                  <LeadCard view={view} width={700} height={210} desk />
                  <AreasTable view={view} />
                </div>
                <div className="flex flex-col gap-5">
                  <SinceCard changes={changes} at={prior?.at ?? null} desk />
                  <IncidentsCard feed={feed} arrivals={arrivals} now={now} limit={5} chips desk />
                </div>
              </div>
            </main>
          </>
        )}
      </div>
    </div>
  );
}

function Nothing({ scope, leadership }: { scope: string; leadership: boolean }) {
  return (
    <main id="main-content" className="flex flex-col gap-4 p-6">
      <h1 className="m-0 text-[26px] font-black" style={ARCHIVO}>
        No race in progress
      </h1>
      <p className="m-0 text-[15px] text-[#2d3748]">
        Nothing to show for {scope.toLowerCase().startsWith("all") ? "today" : scope} yet. This page fills in while an
        election day is in progress.
      </p>
      {leadership ? (
        <Link href={EXEC_LEADERSHIP} className="min-h-11 text-[15px] font-bold text-[#0c2d52]">
          All races
        </Link>
      ) : null}
      <p className="m-0 text-[12px] text-[#5b6576]">{FIGURES_NOTE}</p>
      <PhoneSignOut />
    </main>
  );
}

function RaceSwitcher({
  races,
  race,
  onPick,
  wide = false,
}: {
  races: ExecRace[];
  race: ExecRace;
  onPick: (r: ExecRace) => void;
  wide?: boolean;
}) {
  const label = `${testLabel(race.type_label, race.is_test)} · ${shortDate(race.date)}`;
  const face = (
    <>
      <span
        className="flex size-[30px] flex-none items-center justify-center rounded-full bg-[#0b6b3a] text-[10px] font-black text-white"
        style={ARCHIVO}
        aria-hidden="true"
      >
        {race.type_label.slice(0, 3).toUpperCase()}
      </span>
      <span className="flex min-w-0 flex-1 flex-col text-left leading-[1.15]">
        <span className="truncate text-[11px] font-semibold text-[#9fb1c9]">{label}</span>
        <span className="truncate text-[14px] font-extrabold">{race.area_name}</span>
      </span>
    </>
  );
  const box = `relative flex min-h-11 min-w-0 items-center gap-2 border border-white/10 bg-white/[.08] py-1.5 pl-1.5 pr-3 text-[#e8eef6] ${wide ? "rounded-2xl" : "rounded-full"}`;
  // Limited to one race: just that race, no dropdown.
  if (races.length <= 1) return <div className={box}>{face}</div>;
  const id = `race-${wide ? "d" : "p"}`;
  return (
    <div className={box}>
      {face}
      <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true" className="flex-none">
        <path d="M3.5 5.5L7 9l3.5-3.5" fill="none" stroke="#9fb1c9" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      <label htmlFor={id} className="sr-only">
        Race
      </label>
      <select
        id={id}
        className="absolute inset-0 cursor-pointer opacity-0"
        value={`${race.election_id}:${race.area_id}`}
        onChange={(e) => {
          const r = races.find((x) => `${x.election_id}:${x.area_id}` === e.target.value);
          if (r) onPick(r);
        }}
      >
        {races.map((r) => (
          <option key={`${r.election_id}:${r.area_id}`} value={`${r.election_id}:${r.area_id}`}>
            {testLabel(r.type_label, r.is_test)} · {r.area_name}
          </option>
        ))}
      </select>
    </div>
  );
}

function ChangeBadge({ view }: { view: ExecView }) {
  if (view.change === null || !view.change_since) return null;
  const up = view.change > 0;
  const flat = view.change === 0;
  const tone = flat
    ? "bg-white/10 text-[#cfd9e6]"
    : up
      ? "bg-[rgba(74,222,128,.14)] text-[#86efac]"
      : "bg-[rgba(242,181,50,.16)] text-[#fde4a6]";
  return (
    <span className={`${PILL} ${tone}`}>
      {flat ? null : (
        <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true" style={{ transform: up ? undefined : "rotate(180deg)" }}>
          <path d="M5 1.5L9 7H1z" fill="currentColor" />
        </svg>
      )}
      <span className="sr-only">{flat ? "No change" : up ? "Up" : "Down"}</span>
      <span className={MONO}>{count(Math.abs(view.change))}</span> since {lagosTime(view.change_since)}
    </span>
  );
}

function PartyPair({ view, desk = false }: { view: ExecView; desk?: boolean }) {
  const lead = view.lead!;
  const share = twoPartyShare(lead.own_votes, lead.rival_votes);
  const big = desk ? "text-[28px]" : "text-[20px]";
  return (
    <div className="flex flex-col gap-2.5">
      <div className="flex items-end justify-between">
        <span className="flex flex-col">
          <span className="text-[12px] font-extrabold text-[#4ade80] lg:text-[13px]">{lead.own}</span>
          <span className={`${MONO} ${big} font-semibold text-white`}>{count(lead.own_votes)}</span>
        </span>
        {desk ? null : <span className="pb-[3px] text-[11px] text-[#8ea2bd]">two-party share</span>}
        <span className="flex flex-col text-right">
          <span className="text-[12px] font-extrabold text-[#b6c2d4] lg:text-[13px]">{lead.rival ?? "No rival"}</span>
          <span className={`${MONO} ${big} font-medium text-[#cfd9e6]`}>{count(lead.rival_votes)}</span>
        </span>
      </div>
      <ShareBar share={share} dark height={desk ? 16 : 14} />
      <div className="flex justify-between text-[12px] text-[#9fb1c9]">
        <span className={`${MONO} text-[#e8eef6]`}>{share === null ? "–" : `${share}%`}</span>
        <span>{desk ? "two-party share · halfway line" : "halfway"}</span>
        <span className={MONO}>{share === null ? "–" : `${Math.round((100 - share) * 10) / 10}%`}</span>
      </div>
      {desk ? (
        <span className="text-[12px] text-[#8ea2bd]">
          All other parties <span className={MONO}>{count(view.others)}</span>
        </span>
      ) : null}
    </div>
  );
}

/** No "our party" set for the election: the party figures, largest first, with no lead line. */
function PartyList({ view }: { view: ExecView }) {
  const rows = [...view.parties].sort((a, b) => b.votes - a.votes);
  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-[13px] font-semibold text-[#9fb1c9]">{testLabel("Approved votes", view.race.is_test)}</span>
      {rows.map((p) => (
        <span key={p.code} className="flex justify-between text-[14px]">
          <span className="font-bold">{p.party_name}</span>
          <span className={`${MONO} text-white`}>{count(p.votes)}</span>
        </span>
      ))}
    </div>
  );
}

function PhoneHeader({ data, view, onPick }: { data: ExecDashboard; view: ExecView; onPick: (r: ExecRace) => void }) {
  const test = view.race.is_test;
  const line = view.lead ? leadLine(view.lead) : null;
  return (
    <header className="flex flex-col gap-[18px] rounded-b-[30px] bg-[#0a1f3a] px-4 pb-5 pt-3 text-[#e8eef6]">
      <div className="flex min-h-11 items-center justify-between gap-2">
        <RaceSwitcher races={data.races} race={view.race} onPick={onPick} />
        <span className="flex flex-none items-center gap-2">
          {test ? <TestBadge dark /> : null}
          <LiveBadge at={data.updated_at} dark />
        </span>
      </div>
      {data.leadership || !view.whole_race ? (
        <div className="-my-2 flex items-center justify-between gap-2 text-[13px]">
          {!view.whole_race ? (
            <span className="font-semibold text-[#cfd9e6]">
              {view.view_name} · part of {view.race.area_name}
            </span>
          ) : (
            <span />
          )}
          {data.leadership ? (
            <Link href={EXEC_LEADERSHIP} className="flex min-h-11 items-center font-bold text-[#cfd9e6]">
              All races
            </Link>
          ) : null}
        </div>
      ) : null}
      {line ? (
        <div className="flex flex-col gap-0.5">
          <span className="text-[13px] font-semibold text-[#9fb1c9]">{testLabel(line.label, test)}</span>
          <div className="flex items-end justify-between gap-2">
            <span className={`${MONO} text-[60px] font-semibold leading-[.95] tracking-[-0.05em] text-white`}>{line.figure}</span>
            <span className="mb-2">
              <ChangeBadge view={view} />
            </span>
          </div>
        </div>
      ) : null}
      {view.lead ? <PartyPair view={view} /> : <PartyList view={view} />}
      <Tiles view={view} />
      <p className="m-0 text-[11px] leading-normal text-[#8ea2bd]">{FIGURES_NOTE}</p>
    </header>
  );
}

function Tiles({ view }: { view: ExecView }) {
  const test = view.race.is_test;
  const pct = view.units ? Math.round((view.approved / view.units) * 100) : 0;
  return (
    <div className="grid grid-cols-3 gap-2">
      <div className="flex flex-col gap-1.5 rounded-2xl bg-white/[.06] px-3 py-2.5">
        <span className="text-[11px] font-semibold text-[#9fb1c9]">{testLabel("Counted", test)}</span>
        <span className={`${MONO} text-[20px] font-semibold text-white`}>{pct}%</span>
        <span className="flex h-1 rounded-sm bg-white/[.12]">
          <span className="rounded-sm bg-white" style={{ width: `${pct}%` }} />
        </span>
        <span className={`${MONO} text-[11px] text-[#9fb1c9]`}>
          {count(view.approved)} / {count(view.units)} units
        </span>
      </div>
      <div className="flex flex-col gap-1.5 rounded-2xl bg-white/[.06] px-3 py-2.5">
        <span className="text-[11px] font-semibold text-[#9fb1c9]">{testLabel("Awaiting approval", test)}</span>
        <span className={`${MONO} text-[20px] font-semibold text-white`}>{count(view.waiting)}</span>
        <span className="text-[11px] text-[#9fb1c9]">not in totals yet</span>
      </div>
      {view.inec_running ? (
        <div className="flex flex-col gap-1.5 rounded-2xl bg-[rgba(242,181,50,.12)] px-3 py-2.5">
          <span className="text-[11px] font-semibold text-[#f6cf74]">{testLabel("INEC differs", test)}</span>
          <span className={`${MONO} text-[20px] font-semibold text-[#fde4a6]`}>{count(view.differs)}</span>
          <span className="text-[11px] text-[#f6cf74]">{view.differs === 1 ? "unit" : "units"}</span>
        </div>
      ) : (
        <div className="flex flex-col gap-1.5 rounded-2xl bg-white/[.06] px-3 py-2.5">
          <span className="text-[11px] font-semibold text-[#9fb1c9]">{testLabel("INEC differs", test)}</span>
          <span className="text-[12px] font-semibold leading-snug text-[#9fb1c9]">INEC check not running yet</span>
        </div>
      )}
    </div>
  );
}

function DeskHero({ view }: { view: ExecView }) {
  const test = view.race.is_test;
  const line = view.lead ? leadLine(view.lead) : null;
  const pct = view.units ? (view.approved / view.units) * 100 : 0;
  const waitingPct = view.units ? (view.waiting / view.units) * 100 : 0;
  return (
    <section
      aria-label="Standing"
      className="grid grid-cols-[minmax(0,1.1fr)_minmax(0,1.4fr)_minmax(0,1fr)] items-center gap-9 rounded-[28px] bg-[#0a1f3a] px-[30px] py-[26px] text-[#e8eef6]"
    >
      <div className="flex flex-col gap-1.5">
        {line ? (
          <>
            <span className="text-[14px] font-semibold text-[#9fb1c9]">{testLabel(line.label, test)}</span>
            <span className={`${MONO} text-[72px] font-semibold leading-[.95] tracking-[-0.05em] text-white`}>{line.figure}</span>
            <span className="self-start">
              <ChangeBadge view={view} />
            </span>
          </>
        ) : (
          <span className="text-[14px] font-semibold text-[#9fb1c9]">No party is set for this election: party figures only.</span>
        )}
      </div>
      {view.lead ? <PartyPair view={view} desk /> : <PartyList view={view} />}
      <div className="flex flex-col gap-3.5">
        <div className="flex flex-col gap-1.5">
          <div className="flex justify-between text-[13px]">
            <span className="text-[#9fb1c9]">{testLabel("Units counted", test)}</span>
            <span className={`${MONO} text-white`}>
              {count(view.approved)} / {count(view.units)}
            </span>
          </div>
          <span className="flex h-1.5 rounded-[3px] bg-white/[.12]">
            <span className="rounded-[3px] bg-white" style={{ width: `${pct}%` }} />
            <span className="bg-[#5d7aa6]" style={{ width: `${waitingPct}%` }} />
          </span>
          <span className="text-[12px] text-[#9fb1c9]">
            <span className={MONO}>{percent(view.approved, view.units)}</span> in · <span className={MONO}>{count(view.waiting)}</span> more
            awaiting approval, not in totals yet
          </span>
        </div>
        {view.inec_running ? (
          <div className="flex items-center justify-between rounded-[14px] bg-[rgba(242,181,50,.12)] px-3 py-2.5">
            <span className="text-[13px] font-bold text-[#f6cf74]">{testLabel("INEC differs", test)}</span>
            <span className={`${MONO} text-[20px] font-semibold text-[#fde4a6]`}>
              {count(view.differs)} {view.differs === 1 ? "unit" : "units"}
            </span>
          </div>
        ) : (
          <div className="flex items-center justify-between gap-2 rounded-[14px] bg-white/[.06] px-3 py-2.5">
            <span className="text-[13px] font-bold text-[#9fb1c9]">{testLabel("INEC differs", test)}</span>
            <span className="text-right text-[13px] font-semibold text-[#9fb1c9]">INEC check not running yet</span>
          </div>
        )}
      </div>
    </section>
  );
}

function SinceCard({ changes, at, desk = false }: { changes: Change[]; at: number | null; desk?: boolean }) {
  // A first visit (no snapshot yet) hides the card.
  if (at === null) return null;
  const id = desk ? "d-new" : "h-new";
  return (
    <section aria-labelledby={id} className={`${CARD} flex flex-col gap-3 px-4 py-3.5 lg:px-5 lg:py-[18px]`}>
      <div className="flex items-baseline justify-between">
        <h2 id={id} className={`${H2} !text-[15px] lg:!text-[16px]`} style={ARCHIVO}>
          Since you last looked
        </h2>
        <span className={SUB}>
          at <span className={MONO}>{lagosTime(new Date(at).toISOString())}</span>
        </span>
      </div>
      {changes.length ? (
        changes.map((c) => (
          <div key={c.text} className="flex items-center gap-3">
            <span
              className={`${MONO} flex size-[34px] flex-none items-center justify-center rounded-[11px] text-[12px] font-semibold`}
              style={{ background: CHANGE_TONE[c.tone].bg, color: CHANGE_TONE[c.tone].fg }}
              aria-hidden="true"
            >
              {c.icon}
            </span>
            <span className="text-[14px] leading-[1.35]">{c.text}</span>
          </div>
        ))
      ) : (
        <p className="m-0 text-[14px] text-[#5b6576]">Nothing new.</p>
      )}
    </section>
  );
}

function LeadCard({ view, width, height, desk = false }: { view: ExecView; width: number; height: number; desk?: boolean }) {
  const id = desk ? "d-lead" : "h-lead";
  return (
    <section aria-labelledby={id} className={`${CARD} flex flex-col gap-2 p-4 lg:px-6 lg:py-[22px]`}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id={id} className={H2} style={ARCHIVO}>
          {testLabel("Lead over the evening", view.race.is_test)}
        </h2>
        <span className={`${SUB} flex items-center gap-1.5`}>
          {!view.whole_race ? <span className={`${PILL} bg-[#eeede8] text-[#4a5568]`}>Whole race</span> : null}
          {desk ? "votes ahead, approved results only" : "votes ahead"}
        </span>
      </div>
      {!view.lead ? (
        <p className="m-0 text-[14px] text-[#5b6576]">No party is set for this election, so there is no lead to follow.</p>
      ) : !view.trend_available ? (
        <p className="m-0 text-[14px] text-[#5b6576]">No trend is kept for this race.</p>
      ) : view.trend.length < 2 ? (
        <p className="m-0 text-[14px] text-[#5b6576]">The trend starts after the first approved results.</p>
      ) : (
        <TrendChart points={view.trend} width={width} height={height} />
      )}
    </section>
  );
}

function AreasCard({ view, limit, onMore }: { view: ExecView; limit?: number; onMore?: () => void }) {
  const bars = divergingBars(view.children);
  const rows = view.children.map((c, i) => ({ c, bar: bars[i] }));
  const shown = limit ? rows.slice(0, limit) : rows;
  return (
    <section aria-labelledby="h-areas" className={`${CARD} flex flex-col px-4 pb-1.5 pt-4`}>
      <div className="flex items-baseline justify-between pb-1.5">
        <h2 id="h-areas" className={H2} style={ARCHIVO}>
          {view.child_title}
        </h2>
        <span className={SUB}>closest first</span>
      </div>
      {view.lead ? (
        <div className="flex justify-between pb-2 text-[11px] font-bold text-[#5b6576]">
          <span>{view.lead.rival ?? "Rival"} ahead</span>
          <span>{view.lead.own} ahead</span>
        </div>
      ) : null}
      {shown.map(({ c, bar }) => {
        const pill = view.lead ? marginPill(c.margin, view.lead.own, view.lead.rival) : null;
        return (
          <div key={c.id} className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-2 border-t border-[#efece4] py-3">
            <span className="text-[15px] font-extrabold">{c.area_name}</span>
            {pill && c.approved > 0 ? (
              <span className={`${PILL} ${MONO} !text-[12px]`} style={pill.ours ? OURS : THEIRS}>
                {pill.text}
              </span>
            ) : (
              <span className={`${PILL} bg-[#f2f0ea] text-[#5b6576]`}>No results yet</span>
            )}
            <div className="col-span-2">
              <DivergingBar left={bar.left} right={bar.right} />
            </div>
            <span className={`${SUB} col-span-2`}>
              <span className={MONO}>
                {count(c.approved)} / {count(c.units)}
              </span>{" "}
              units counted · <span className={MONO}>{percent(c.approved, c.units)}</span>
            </span>
          </div>
        );
      })}
      {limit && rows.length > limit ? (
        <button type="button" onClick={onMore} className="min-h-11 border-t border-[#efece4] text-left text-[13px] font-extrabold text-[#0c2d52]">
          See all {rows.length}
        </button>
      ) : null}
      {!rows.length ? <p className="m-0 border-t border-[#efece4] py-3 text-[14px] text-[#5b6576]">No units here.</p> : null}
    </section>
  );
}

function AreasTable({ view }: { view: ExecView }) {
  const bars = divergingBars(view.children);
  const TH = "px-3 pb-3.5 pt-1 text-left text-[12px] font-bold text-[#5b6576]";
  const TD = "border-t border-[#efece4] px-3 py-3.5 text-[14px]";
  const noun = view.child_title === "Local governments" ? "Local government" : view.child_title.replace(/s$/, "");
  return (
    <section id="d-areas" aria-labelledby="d-areas-h" className={`${CARD} flex scroll-mt-4 flex-col gap-2 px-6 pb-2.5 pt-[22px]`}>
      <div className="flex items-baseline justify-between">
        <h2 id="d-areas-h" className={H2} style={ARCHIVO}>
          {view.child_title}
        </h2>
        <span className={SUB}>closest first</span>
      </div>
      <table className="w-full border-collapse">
        <thead>
          <tr>
            <th scope="col" className={TH}>
              {noun}
            </th>
            <th scope="col" className={`${TH} w-[34%]`}>
              {view.lead ? `${view.lead.rival ?? "Rival"} ahead · ${view.lead.own} ahead` : "Margin"}
            </th>
            <th scope="col" className={`${TH} !text-right`}>
              Margin
            </th>
            <th scope="col" className={`${TH} !text-right`}>
              Counted
            </th>
            <th scope="col" className={`${TH} !text-right`}>
              INEC differs
            </th>
          </tr>
        </thead>
        <tbody>
          {view.children.map((c, i) => {
            const pill = view.lead ? marginPill(c.margin, view.lead.own, view.lead.rival) : null;
            return (
              <tr key={c.id}>
                <th scope="row" className={`${TD} text-left text-[15px] font-extrabold`}>
                  {c.area_name}
                </th>
                <td className={TD}>
                  <DivergingBar left={bars[i].left} right={bars[i].right} />
                </td>
                <td className={`${TD} text-right`}>
                  {pill && c.approved > 0 ? (
                    <span className={`${PILL} ${MONO}`} style={pill.ours ? OURS : THEIRS}>
                      {pill.text}
                    </span>
                  ) : (
                    <span className={`${PILL} bg-[#f2f0ea] text-[#5b6576]`}>No results yet</span>
                  )}
                </td>
                <td className={`${TD} ${MONO} whitespace-nowrap text-right text-[#5b6576]`}>
                  {count(c.approved)} / {count(c.units)} · {percent(c.approved, c.units)}
                </td>
                <td className={`${TD} ${MONO} text-right font-semibold`} style={{ color: view.inec_running && c.differs ? "#8a4b00" : "#5b6576" }}>
                  {view.inec_running ? count(c.differs) : "–"}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {!view.inec_running ? <p className="m-0 pb-2 text-[12px] text-[#5b6576]">INEC check not running yet.</p> : null}
    </section>
  );
}

function InecCard({ view }: { view: ExecView }) {
  const rows = view.children.filter((c) => c.differs > 0).sort((a, b) => b.differs - a.differs);
  return (
    <section aria-labelledby="h-inec" className={`${CARD} flex flex-col gap-2 px-4 pb-1.5 pt-4`}>
      <h2 id="h-inec" className={H2} style={ARCHIVO}>
        {testLabel("INEC check", view.race.is_test)}
      </h2>
      {!view.inec_running ? (
        <p className="m-0 pb-3 text-[14px] text-[#5b6576]">
          INEC check not running yet: no unit has been compared with INEC&apos;s IReV images.
        </p>
      ) : (
        <>
          <p className="m-0 pb-2 text-[14px]">
            <span className={`${MONO} font-semibold`}>{count(view.differs)}</span>{" "}
            {view.differs === 1 ? "unit differs" : "units differ"} from INEC&apos;s IReV images in {view.view_name}.
          </p>
          {rows.map((c) => (
            <div key={c.id} className="flex justify-between border-t border-[#efece4] py-3">
              <span className="text-[15px] font-extrabold">{c.area_name}</span>
              <span className={`${MONO} font-semibold text-[#8a4b00]`}>{count(c.differs)}</span>
            </div>
          ))}
        </>
      )}
    </section>
  );
}

const FILTERS: Array<{ key: "all" | Severity; label: string }> = [
  { key: "all", label: "All" },
  { key: "critical", label: "Critical" },
  { key: "serious", label: "Serious" },
  { key: "low", label: "Low" },
];

const CHIP_TONE: Record<Severity, string> = {
  critical: "bg-[#fde8e8] text-[#b42318]",
  serious: "bg-[#fef3c7] text-[#8a4b00]",
  low: "bg-[#eeede8] text-[#4a5568]",
};

function IncidentsCard({
  feed,
  arrivals,
  now,
  limit,
  onMore,
  chips = false,
  desk = false,
}: {
  feed: ExecFeed | null;
  arrivals: Map<string, number>;
  now: number;
  limit?: number;
  onMore?: () => void;
  chips?: boolean;
  desk?: boolean;
}) {
  const [filter, setFilter] = useState<"all" | Severity>("all");
  const items = (feed?.items ?? []).filter((i) => filter === "all" || i.severity === filter);
  const shown = limit ? items.slice(0, limit) : items;
  const id = desk ? "d-inc" : "h-inc";
  return (
    <section id={id} aria-labelledby={`${id}-h`} className={`${CARD} flex scroll-mt-4 flex-col px-4 pb-1.5 pt-3 lg:px-5 lg:pt-4`}>
      <div className="flex items-center justify-between">
        <h2 id={`${id}-h`} className={H2} style={ARCHIVO}>
          {desk ? "Incidents" : "Latest incidents"}
        </h2>
        {limit && onMore && (feed?.total ?? 0) > limit ? (
          <button type="button" onClick={onMore} className="flex min-h-11 items-center text-[13px] font-extrabold text-[#0c2d52]">
            See all {count(feed?.total ?? 0)}
          </button>
        ) : (
          <span className={`${SUB} flex min-h-11 items-center`}>
            <span className={MONO}>{count(feed?.total ?? 0)}</span>&nbsp;today · live
          </span>
        )}
      </div>
      {chips && feed ? (
        <div className="flex flex-wrap gap-1.5 pb-1.5 pt-2" role="group" aria-label="Show">
          {FILTERS.map((f) => {
            const on = filter === f.key;
            return (
              <button
                key={f.key}
                type="button"
                aria-pressed={on}
                onClick={() => setFilter(f.key)}
                className={`${PILL} min-h-11 !px-3.5 ${on ? "bg-[#0e1726] text-white" : f.key === "all" ? "bg-[#eeede8] text-[#2d3748]" : CHIP_TONE[f.key]}`}
              >
                {f.label}
                {f.key === "all" ? "" : ` ${feed.counts[f.key]}`}
              </button>
            );
          })}
        </div>
      ) : null}
      {shown.map((i) => (
        <IncidentRow key={i.id} item={i} fresh={isNew(arrivals, i.id, now)} compact={desk} />
      ))}
      {!feed ? (
        <p role="status" className="m-0 py-3 text-[14px] text-[#5b6576]">
          Loading…
        </p>
      ) : null}
      {feed && !shown.length ? (
        <p className="m-0 border-t border-[#efece4] py-3 text-[14px] text-[#5b6576]">
          No incidents{filter === "all" ? "" : " of this kind"} reported.
        </p>
      ) : null}
    </section>
  );
}
