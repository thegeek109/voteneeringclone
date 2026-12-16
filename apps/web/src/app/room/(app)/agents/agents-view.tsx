"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import {
  AgentCard,
  AgentRow,
  AgentTableHead,
  AssignByPhone,
  errorText,
} from "@/components/agent-rows";
import { ElectionPickerView, useElectionDays } from "@/components/election-picker";
import { VoiceCall } from "@/components/voice-call";
import { FilterChips } from "@/components/inec";
import { PuCode } from "@/components/pu-code";
import { DemoBanner, LoadState, Mono, Panel } from "@/components/results";
import { Badge, Button, buttonClass, Field, Notice } from "@/components/ui";
import {
  agentsHref,
  coverageCardLine,
  coveragePath,
  coverageShare,
  coverageStatus,
  coverageWithin,
  downloadHref,
  importArea,
  importHref,
  levelNoun,
  showsFollowUp,
  sortCoverage,
  type CoverageArea,
  type CoverageChild,
  type CoverageCounts,
  type CoverageOrder,
} from "@/lib/agents/coverage";
import {
  FOLLOW_UP_PAGE,
  FOLLOW_UPS,
  followUpEmpty,
  followUpPath,
  followUpTitle,
  onList,
  WARD_FILTERS,
  WARD_MAX,
  type FollowUp,
} from "@/lib/agents/follow-up";
import { api } from "@/lib/api/client";
import type { Agent, Page, PollingUnitRef } from "@/lib/api/types";
import { canCall, type CallFilter } from "@/lib/calls/calls";
import { cn } from "@/lib/cn";
import { areaName } from "@/lib/format/area";
import { formatCount } from "@/lib/format/number";
import { phoneSearchTerm } from "@/lib/format/phone";
import { groupByState, placeName, type Level } from "@/lib/results/national";
import { usePolled } from "@/lib/results/use-summary";
import { useMe } from "../room-session";
import { PinDialog } from "../setup/pin-dialog";

interface WardAgent {
  polling_unit: PollingUnitRef;
  agent: Agent;
  notes: string | null;
}

type Coverage = CoverageArea<WardAgent, PollingUnitRef>;

const LINK = "font-bold text-brand underline-offset-2 hover:underline";

const place = (level: string, name: string) => placeName(level as Level, name, areaName);

export function AgentsView() {
  const me = useMe();
  const isAdmin = me.role === "admin" || me.role === "super_admin";
  const calling = canCall(me.role);
  const params = useSearchParams();
  const router = useRouter();
  const within = params.getAll("within");
  const picker = useElectionDays(params.get("election"));
  const tab = picker.tab;
  const [version, setVersion] = useState(0);
  const [order, setOrder] = useState<CoverageOrder>("least");
  const [pinFor, setPinFor] = useState<Agent | null>(null);

  // After a change (Move, Assign, a new PIN) the area is loaded again.
  const path = tab ? `${coveragePath(tab.id, within)}${version ? `&v=${version}` : ""}` : null;
  const view = usePolled<Coverage>(path);
  const v = view.data && tab && view.data.election.id === tab.id ? view.data : null;

  // A coordinator asked for an area above (or beside) their own: show theirs, and say so in the URL.
  useEffect(() => {
    if (v?.moved_home && tab) router.replace(agentsHref(tab.id, coverageWithin(v.crumbs)));
  }, [v, tab, router]);

  const here = v ? coverageWithin(v.crumbs) : within;
  const open = (c: CoverageChild) => (tab ? agentsHref(tab.id, [...here, `${c.level}:${c.id}`]) : "#");
  const homeDepth = v?.home ? v.home.length : 0;
  const last = v ? v.crumbs[v.crumbs.length - 1] : null;
  const label = v?.election.short_label ?? tab?.type_label ?? "";
  const title = !v || !last || v.level === "nigeria" ? `${label} agents · Nigeria` : place(last.level, last.name);
  const imp = v && isAdmin ? importArea(v) : null;
  const changed = () => setVersion((n) => n + 1);

  return (
    <>
      <DemoBanner />
      <main id="main-content" className="flex flex-1 flex-col gap-5 px-4 pb-10 pt-6 md:px-8">
        {picker.days && picker.days.length === 0 ? <Notice tone="info">No elections are set up yet.</Notice> : null}
        <ElectionPickerView state={picker} onPick={(id) => router.push(agentsHref(id))} />
        <p className="-mt-2 m-0 text-[14px] text-ink-secondary">
          Agent lists are per election: a polling unit can have a different agent for each election of the day, or one
          person for several.
        </p>

        {tab ? <FindAgent electionId={tab.id} isAdmin={isAdmin} calling={calling} onPin={setPinFor} /> : null}
        {tab && calling ? (
          <div className="-mt-2 flex flex-wrap items-center gap-3">
            <VoiceCall election={tab.id} hint="Say “call” and a name, “call polling unit” and its code, or “call ward agent” and the ward." />
          </div>
        ) : null}

        {v ? (
          <nav aria-label="Where you are" className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
            {v.crumbs.map((c, i) => {
              const name = c.level === "nigeria" ? "Nigeria" : place(c.level, c.name);
              const isLast = i === v.crumbs.length - 1;
              // Coordinators: the steps above their own area are plain text.
              const linkable = !isLast && i >= homeDepth;
              return (
                <span key={`${c.level}-${c.id ?? "ng"}`} className="flex items-center gap-2">
                  {i > 0 ? <span aria-hidden="true" className="text-ink-muted">›</span> : null}
                  {linkable && tab ? (
                    <Link href={agentsHref(tab.id, coverageWithin(v.crumbs.slice(0, i + 1)))} className={LINK}>{name}</Link>
                  ) : (
                    <span aria-current={isLast ? "page" : undefined} className={isLast ? "font-bold" : "text-ink-secondary"}>{name}</span>
                  )}
                </span>
              );
            })}
          </nav>
        ) : null}

        {view.error && v ? <Notice tone="warning">Could not refresh: {view.error}</Notice> : null}
        <LoadState loading={Boolean(tab) && !v} error={view.error}>
          {v && tab ? (
            <>
              <header className="flex flex-wrap items-end justify-between gap-3">
                <div className="flex min-w-0 flex-col gap-1.5">
                  <h1 className="m-0 font-display text-[30px] leading-tight tracking-[-0.6px] md:text-[38px]">{title}</h1>
                  <p className="m-0 text-[15px] text-ink-secondary">
                    {v.election.day_label ? `${v.election.day_label} · ` : ""}
                    {formatCount(v.area.polling_units)} polling units vote in the {label} election here
                  </p>
                </div>
                {isAdmin && v.level !== "nigeria" && v.level !== "zone" ? (
                  <div className="flex flex-wrap gap-2">
                    {imp && v.election.day_id ? (
                      <Link href={importHref(v.election.day_id, v.election.id, imp.level, imp.id)} className={buttonClass("primary")}>
                        Import agents for this {imp.noun}
                      </Link>
                    ) : null}
                    <a href={downloadHref(tab.id, here)} download className={buttonClass("secondary")}>
                      Download {label} agents (CSV)
                    </a>
                  </div>
                ) : null}
              </header>

              <Tiles c={v.area} label={label} />

              {v.child_level === "polling_unit" ? (
                <WardTable v={v} isAdmin={isAdmin} calling={calling} onChanged={changed} onPin={setPinFor} />
              ) : (
                <Cards v={v} label={label} order={order} setOrder={setOrder} open={open} />
              )}

              {showsFollowUp(v) && calling ? (
                <FollowUpPanel
                  key={`${tab.id}-${here.join("/")}`}
                  electionId={tab.id}
                  within={here}
                  where={levelNoun(v.level)}
                  label={label}
                  onLogged={changed}
                />
              ) : null}
            </>
          ) : null}
        </LoadState>

        <p className="m-0 border-t border-line pt-4 text-[13px] text-ink-muted">
          Counts are polling units that vote in this election, each counted once. &quot;Not reached&quot;: called, but no call
          answered in the last 2 hours; &quot;Never called&quot;: nobody has called them yet. Both are shown while the day is
          open. Follow-up lists use this election&apos;s agent list.
        </p>
      </main>
      {isAdmin ? (
        <PinDialog
          agent={pinFor}
          onClose={(issued) => {
            setPinFor(null);
            if (issued) changed();
          }}
        />
      ) : null}
    </>
  );
}

function pct(n: number, of: number): string {
  if (of <= 0) return "0%";
  const p = (n / of) * 100;
  return `${p > 0 && p < 1 ? "<1" : Math.floor(p)}%`;
}

function Tiles({ c, label }: { c: CoverageCounts; label: string }) {
  const tiles = [
    { label: "Polling units", value: c.polling_units, note: `vote in the ${label} election`, tone: "" },
    { label: `With a ${label} agent`, value: c.with_agent, note: `${pct(c.with_agent, c.polling_units)} covered`, tone: "" },
    { label: "Without an agent", value: c.without_agent, note: "need an agent", tone: c.without_agent > 0 ? "text-st-flag-fg" : "" },
    { label: "PIN issued", value: c.pin_issued, note: `of ${formatCount(c.with_agent)} agents`, tone: "" },
    { label: "Signed in", value: c.signed_in, note: `of ${formatCount(c.with_agent)} agents`, tone: "" },
    ...(c.not_reached !== null
      ? [{ label: "Not reached", value: c.not_reached, note: "called, no answer in 2 hours", tone: c.not_reached > 0 ? "text-st-flag-fg" : "" }]
      : []),
    ...(c.never_called !== null && c.never_called !== undefined
      ? [{ label: "Never called", value: c.never_called, note: "nobody has called them yet", tone: "" }]
      : []),
  ];
  return (
    <ul
      aria-label="Summary"
      className={cn("m-0 grid list-none grid-cols-2 gap-3 p-0 md:grid-cols-3", tiles.length > 5 ? "xl:grid-cols-6" : "xl:grid-cols-5")}
    >
      {tiles.map((t) => (
        <li key={t.label} className="flex min-w-0 flex-col gap-1 rounded-2xl border border-line bg-surface px-4 py-3.5">
          <span className="text-[13px] font-bold text-ink-secondary">{t.label}</span>
          <Mono className={cn("text-[26px] leading-tight", t.tone)}>{formatCount(t.value)}</Mono>
          <span className="text-[13px] text-ink-muted">{t.note}</span>
        </li>
      ))}
    </ul>
  );
}

function Bar({ c }: { c: CoverageCounts }) {
  return (
    <span aria-hidden="true" className="block h-1.5 w-full overflow-hidden rounded-full bg-line">
      <span className="block h-full bg-brand" style={{ width: `${Math.min(100, coverageShare(c) * 100)}%` }} />
    </span>
  );
}

function Chevron() {
  return (
    <svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true" className="ml-auto flex-none text-ink-muted">
      <path d="M8 5l5 5-5 5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function Cards({
  v,
  label,
  order,
  setOrder,
  open,
}: {
  v: Coverage;
  label: string;
  order: CoverageOrder;
  setOrder: (o: CoverageOrder) => void;
  open: (c: CoverageChild) => string;
}) {
  const groups = groupByState(sortCoverage(v.children, order));
  const grouped = groups.length > 0 && groups[0].state !== null;
  const mutedFor = (state: string | null) => (grouped ? v.left_out.filter((m) => m.state_name === state) : v.left_out);
  return (
    <section aria-label={`${v.child_label} in this area`} className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="m-0 text-base font-extrabold">
          {v.child_label} <Mono className="text-ink-muted">· {formatCount(v.children.length)}</Mono>
        </h2>
        <div role="group" aria-label="Order" className="flex gap-2">
          {([["least", "Least covered first"], ["az", "A–Z"]] as const).map(([key, text]) => (
            <button
              key={key}
              type="button"
              aria-pressed={order === key}
              onClick={() => setOrder(key)}
              className={cn(
                "min-h-11 rounded-full px-3.5 text-sm font-semibold",
                order === key ? "border-2 border-ink bg-ink text-canvas" : "border-[1.5px] border-line bg-surface text-ink",
              )}
            >
              {text}
            </button>
          ))}
        </div>
      </div>
      {v.children.length === 0 && v.left_out.length === 0 ? (
        <p className="m-0 rounded-xl border border-line-soft px-4 py-5 text-center text-ink-muted">Nothing here votes in this election.</p>
      ) : null}
      {groups.map((g) => (
        <div key={g.state ?? "all"} className="flex flex-col gap-2.5">
          {g.state ? <h3 className="m-0 text-[13px] font-bold uppercase tracking-[0.6px] text-ink-muted">{areaName(g.state)}</h3> : null}
          <ul className="m-0 grid list-none grid-cols-1 gap-3 p-0 sm:grid-cols-[repeat(auto-fill,minmax(260px,1fr))]">
            {g.rows.map((c) => {
              const st = coverageStatus(c.counts);
              return (
                <li key={c.id} className="min-w-0">
                  <Link
                    href={open(c)}
                    className="flex h-full flex-col gap-2.5 rounded-2xl border border-line bg-surface p-4 text-ink no-underline hover:bg-surface-sunken"
                  >
                    <span className="flex items-start justify-between gap-2">
                      <span className="text-[17px] font-bold leading-snug">{place(c.level, c.name)}</span>
                      <Badge tone={st.tone}>{st.label}</Badge>
                    </span>
                    <span className="text-[13px] text-ink-muted">{coverageCardLine(c, v.path, formatCount)}</span>
                    <span className="text-[13px] text-ink-secondary">
                      Polling units with a {label} agent:{" "}
                      <Mono className="whitespace-nowrap text-[14px] text-ink">
                        {formatCount(c.counts.with_agent)} of {formatCount(c.counts.polling_units)}
                      </Mono>
                    </span>
                    <Bar c={c.counts} />
                    <span className="flex min-h-6 flex-wrap items-center gap-2">
                      <Badge tone="none">PIN issued {formatCount(c.counts.pin_issued)}</Badge>
                      <Badge tone="none">Signed in {formatCount(c.counts.signed_in)}</Badge>
                      {c.counts.not_reached !== null ? (
                        <Badge tone={c.counts.not_reached > 0 ? "warning" : "none"}>
                          Not reached {formatCount(c.counts.not_reached)}
                        </Badge>
                      ) : null}
                      <Chevron />
                    </span>
                  </Link>
                </li>
              );
            })}
            {mutedFor(g.state).map((m) => (
              <li key={m.id} className="flex min-w-0 flex-col gap-2 rounded-2xl border border-dashed border-line bg-surface-sunken p-4">
                <span className="flex items-start justify-between gap-2">
                  <span className="text-[17px] font-bold leading-snug text-ink-secondary">{place(m.level, m.name)}</span>
                  <Badge tone="none">Left out</Badge>
                </span>
                <span className="text-[13px] text-ink-muted">{m.reason}</span>
              </li>
            ))}
          </ul>
        </div>
      ))}
      {v.not_contested.length ? (
        <p className="m-0 text-[14px] text-ink-secondary">
          No {label.toLowerCase()} election on this day in:{" "}
          {v.not_contested.map((m, i) => (
            <span key={m.id} title={m.reason}>
              {i > 0 ? ", " : ""}
              {areaName(m.name)}
            </span>
          ))}
          .
        </p>
      ) : null}
    </section>
  );
}

function WardTable({
  v,
  isAdmin,
  calling,
  onChanged,
  onPin,
}: {
  v: Coverage;
  isAdmin: boolean;
  calling: boolean;
  onChanged: () => void;
  onPin: (a: Agent) => void;
}) {
  const electionId = v.election.id;
  const label = v.election.short_label;
  const [editing, setEditing] = useState<string | null>(null);
  const [assigning, setAssigning] = useState<string | null>(null);
  const [filter, setFilter] = useState<CallFilter>("all");
  const [whose, setWhose] = useState<"election" | "day">("election");
  const [calls, setCalls] = useState(0);
  const mine = v.agents ?? [];
  const everyone = v.day_agents ?? [];
  const here = coverageWithin(v.crumbs);
  const lists = useWardLists(calling ? electionId : null, here, `${calls}-${mine.length}`);
  const byElection = filter === "all" ? mine : onList(mine, lists.ids[filter] ?? new Set<string>());
  const agents = whose === "day" ? everyone : byElection;
  const none = v.no_agent ?? [];
  const done = () => {
    setEditing(null);
    setAssigning(null);
    onChanged();
  };
  const key = (w: WardAgent) => `${w.agent.id}-${w.polling_unit.id}`;
  const rowProps = (w: WardAgent) => ({
    agent: w.agent,
    electionId,
    highlight: electionId,
    notes: w.notes,
    canEdit: isAdmin && whose === "election",
    calling,
    onLogged: () => {
      setCalls((n) => n + 1);
      onChanged();
    },
    editing: editing === key(w),
    onEdit: () => setEditing(editing === key(w) ? null : key(w)),
    onGeneratePin: () => onPin(w.agent),
    onChanged: done,
  });
  return (
    <div className="flex flex-col gap-5">
      <Panel label="Agents in this ward" className="overflow-hidden">
        <div className="flex flex-col gap-3 px-5 pb-3 pt-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="m-0 text-base font-extrabold">
              {whose === "day" ? "Everyone on the day's lists" : `${label} agents`}{" "}
              <Mono className="text-ink-muted">· {formatCount(agents.length)}</Mono>
            </h2>
            {v.election.day_id ? (
              <div role="group" aria-label="Whose agents" className="flex gap-2">
                {([["election", `${label} agents`], ["day", "All agents today"]] as const).map(([k, text]) => (
                  <button
                    key={k}
                    type="button"
                    aria-pressed={whose === k}
                    onClick={() => setWhose(k)}
                    className={cn(
                      "min-h-11 rounded-full px-3.5 text-sm font-semibold",
                      whose === k ? "border-2 border-ink bg-ink text-canvas" : "border-[1.5px] border-line bg-surface text-ink",
                    )}
                  >
                    {text}
                  </button>
                ))}
              </div>
            ) : null}
          </div>
          {whose === "day" ? (
            <p className="m-0 text-[13px] text-ink-muted">
              Each person once per polling unit, with the elections they cover there. A polling unit can have a different
              agent for each election.
            </p>
          ) : calling ? (
            <FilterChips
              label="Follow up"
              options={WARD_FILTERS}
              value={filter}
              counts={{ all: mine.length, ...lists.counts }}
              onPick={setFilter}
            />
          ) : null}
          {lists.error ? <Notice tone="warning">Could not load the follow-up lists: {lists.error}</Notice> : null}
        </div>
        <ul className="m-0 list-none p-0 md:hidden" aria-label="Agents">
          {agents.map((w) => (
            <AgentCard key={key(w)} {...rowProps(w)} />
          ))}
        </ul>
        <div className="hidden overflow-x-auto md:block">
          <table className="w-full min-w-[760px] border-collapse text-sm">
            <AgentTableHead canEdit={isAdmin && whose === "election"} calling={calling} />
            <tbody>
              {agents.map((w) => (
                <AgentRow key={key(w)} {...rowProps(w)} />
              ))}
            </tbody>
          </table>
        </div>
        {agents.length === 0 ? (
          <p className="m-0 border-t border-line-soft px-5 py-5 text-center text-ink-muted">
            {whose === "election" && filter !== "all" ? followUpEmpty(filter) : "No agents yet in this ward."}
          </p>
        ) : null}
      </Panel>

      <Panel label="No agent yet" className="overflow-hidden">
        <div className="flex flex-col gap-1 px-5 pb-3 pt-4">
          <h2 className="m-0 text-base font-extrabold">
            No {label} agent yet <Mono className="text-ink-muted">· {formatCount(none.length)}</Mono>
          </h2>
          {none.length === 0 ? (
            <p className="m-0 text-sm font-semibold text-st-ok-fg">Every polling unit in this ward has a {label} agent.</p>
          ) : null}
        </div>
        <ul className="m-0 list-none p-0">
          {none.map((pu) => (
            <li key={pu.id} className="flex flex-col gap-2 border-t border-line-soft px-5 py-2.5">
              <div className="flex items-center gap-2.5">
                <span className="flex flex-1 flex-col gap-0.5">
                  <PuCode code={pu.code} className="text-[13px]" />
                  <span className="text-[13px] text-ink-muted">{pu.name}</span>
                </span>
                <Badge tone="warning">No agent yet</Badge>
                {isAdmin ? (
                  <button
                    type="button"
                    aria-expanded={assigning === pu.id}
                    onClick={() => setAssigning(assigning === pu.id ? null : pu.id)}
                    className="inline-flex min-h-11 items-center rounded-[10px] border-[1.5px] border-line px-3.5 text-sm font-bold"
                  >
                    Assign
                  </button>
                ) : null}
              </div>
              {assigning === pu.id ? <AssignByPhone puCode={pu.code} electionId={electionId} onDone={done} /> : null}
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  );
}

/** Find agent: name, phone or PU code, anywhere in the reader's scope, on this election's list. */
function FindAgent({
  electionId,
  isAdmin,
  calling,
  onPin,
}: {
  electionId: string;
  isAdmin: boolean;
  calling: boolean;
  onPin: (a: Agent) => void;
}) {
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState<Page<Agent> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    if (!search) return;
    let stale = false;
    const q = /^[\d+\s]+$/.test(search) ? phoneSearchTerm(search) : search;
    api<Page<Agent>>(`/agents?${new URLSearchParams({ q, limit: "20", election: electionId })}`).then(
      (p) => {
        if (stale) return;
        setPage(p);
        setError(null);
      },
      (e) => !stale && setError(errorText(e)),
    );
    return () => {
      stale = true;
    };
  }, [search, electionId, version]);

  const rowProps = (a: Agent) => ({
    agent: a,
    electionId,
    highlight: electionId,
    canEdit: isAdmin,
    calling,
    onLogged: () => setVersion((n) => n + 1),
    editing: editing === a.id,
    onEdit: () => setEditing(editing === a.id ? null : a.id),
    onGeneratePin: () => onPin(a),
    onChanged: () => {
      setEditing(null);
      setVersion((n) => n + 1);
    },
  });

  return (
    <section aria-label="Find agent" className="flex flex-col gap-3">
      <form
        role="search"
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          setSearch(query.trim());
        }}
      >
        <div className="min-w-[220px] flex-[1_1_320px] md:flex-none md:basis-[420px]">
          <Field
            id="find-agent"
            label="Find agent"
            placeholder="Name, phone or PU code"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        <Button type="submit" variant="secondary">Search</Button>
        {search ? (
          <Button
            variant="secondary"
            onClick={() => {
              setQuery("");
              setSearch("");
              setPage(null);
            }}
          >
            Clear
          </Button>
        ) : null}
      </form>
      {error ? <Notice tone="error">{error}</Notice> : null}
      {search && page ? (
        <Panel label="Agents found" className="overflow-hidden">
          <p className="m-0 px-5 pb-2 pt-4 text-[13px] text-ink-muted">
            <Mono>{formatCount(page.total)}</Mono> {page.total === 1 ? "agent matches" : "agents match"} &quot;{search}&quot;
            {page.total > page.items.length ? ` · showing the first ${formatCount(page.items.length)}` : ""}
          </p>
          <ul className="m-0 list-none p-0 md:hidden" aria-label="Agents found">
            {page.items.map((a) => (
              <AgentCard key={a.id} {...rowProps(a)} />
            ))}
          </ul>
          <div className="hidden overflow-x-auto md:block">
            <table className="w-full min-w-[760px] border-collapse text-sm">
              <AgentTableHead canEdit={isAdmin} calling={calling} />
              <tbody>
                {page.items.map((a) => (
                  <AgentRow key={a.id} {...rowProps(a)} />
                ))}
              </tbody>
            </table>
          </div>
          {page.items.length === 0 ? (
            <p className="m-0 border-t border-line-soft px-5 py-5 text-center text-ink-muted">No agents match.</p>
          ) : null}
        </Panel>
      ) : null}
    </section>
  );
}

interface WardLists {
  key: string;
  ids: Partial<Record<FollowUp, Set<string>>>;
  counts: Partial<Record<FollowUp, number>>;
  error: string | null;
}

/** The ward's three follow-up lists (who is on each), from the election's agent list. */
function useWardLists(electionId: string | null, within: string[], refresh: string): Omit<WardLists, "key"> {
  const [got, setGot] = useState<WardLists | null>(null);
  const area = within.join("/");
  const key = electionId && area ? `${electionId}/${area}` : "";
  useEffect(() => {
    if (!electionId || !area) return;
    let stale = false;
    const at = `${electionId}/${area}`;
    const w = area.split("/");
    Promise.all(
      FOLLOW_UPS.map((f) =>
        api<Page<Agent>>(followUpPath(electionId, w, f.id, { limit: WARD_MAX })).then((p) => [f.id, p] as const),
      ),
    ).then(
      (pages) => {
        if (stale) return;
        setGot({
          key: at,
          ids: Object.fromEntries(pages.map(([id, p]) => [id, new Set(p.items.map((a) => a.id))])),
          counts: Object.fromEntries(pages.map(([id, p]) => [id, p.total])),
          error: null,
        });
      },
      (e) => !stale && setGot({ key: at, ids: {}, counts: {}, error: errorText(e) }),
    );
    return () => {
      stale = true;
    };
  }, [electionId, area, refresh]);
  // Another ward or election: nothing from the last one.
  return got && got.key === key ? got : { ids: {}, counts: {}, error: null };
}

/** The level above the wards (an LGA, a state constituency): the election's three follow-up lists, each with Call and Copy. */
function FollowUpPanel({
  electionId,
  within,
  where,
  label,
  onLogged,
}: {
  electionId: string;
  within: string[];
  where: string;
  label: string;
  onLogged: () => void;
}) {
  const [list, setList] = useState<FollowUp>("not_reached_2h");
  const [counts, setCounts] = useState<Partial<Record<FollowUp, number>>>({});
  const [page, setPage] = useState<{ list: FollowUp; items: Agent[]; total: number } | null>(null);
  const [shown, setShown] = useState(FOLLOW_UP_PAGE);
  const [error, setError] = useState<string | null>(null);
  const [calls, setCalls] = useState(0);
  const area = within.join("/");

  useEffect(() => {
    let stale = false;
    const w = area.split("/");
    Promise.all(
      FOLLOW_UPS.map((f) =>
        api<Page<Agent>>(followUpPath(electionId, w, f.id, { limit: 1 })).then((p) => [f.id, p.total] as const),
      ),
    ).then(
      (got) => !stale && setCounts(Object.fromEntries(got)),
      () => undefined,
    );
    return () => {
      stale = true;
    };
  }, [electionId, area, calls]);

  useEffect(() => {
    let stale = false;
    api<Page<Agent>>(followUpPath(electionId, area.split("/"), list, { limit: shown })).then(
      (p) => {
        if (stale) return;
        setPage({ list, items: p.items, total: p.total });
        setError(null);
      },
      (e) => !stale && setError(errorText(e)),
    );
    return () => {
      stale = true;
    };
  }, [electionId, area, list, shown, calls]);

  const logged = () => {
    setCalls((n) => n + 1);
    onLogged();
  };
  const rowProps = (a: Agent) => ({
    agent: a,
    electionId,
    highlight: electionId,
    canEdit: false,
    calling: true,
    onLogged: logged,
    editing: false,
    onEdit: () => undefined,
    onGeneratePin: () => undefined,
    onChanged: logged,
  });
  // The page for another list is not shown while the chosen one loads.
  const items = page && page.list === list ? page.items : null;
  const total = page && page.list === list ? page.total : 0;
  const listLabel = FOLLOW_UPS.find((f) => f.id === list)?.label;
  const heading = `Follow up in this ${where}`;

  return (
    <Panel label={heading} className="overflow-hidden">
      <div className="flex flex-col gap-3 px-5 pb-3 pt-4">
        <div className="flex flex-col gap-1">
          <h2 className="m-0 text-base font-extrabold">{heading}</h2>
          <p className="m-0 text-[13px] text-ink-muted">
            {label} agents in this {where}. Call, or copy the number.
          </p>
        </div>
        <FilterChips
          label="Follow-up list"
          options={FOLLOW_UPS}
          value={list}
          counts={counts}
          onPick={(f) => {
            setList(f);
            setShown(FOLLOW_UP_PAGE);
          }}
        />
        {error ? <Notice tone="error">{error}</Notice> : null}
        {items ? (
          <p className="m-0 text-[13px] font-bold text-ink-secondary">
            {followUpTitle(list, total, formatCount)}
            {total > items.length ? ` · showing ${formatCount(items.length)}` : ""}
          </p>
        ) : null}
      </div>
      {items ? (
        <>
          <ul className="m-0 list-none p-0 md:hidden" aria-label={listLabel}>
            {items.map((a) => (
              <AgentCard key={a.id} {...rowProps(a)} />
            ))}
          </ul>
          <div className="hidden overflow-x-auto md:block">
            <table className="w-full min-w-[760px] border-collapse text-sm" aria-label={listLabel}>
              <AgentTableHead canEdit={false} calling />
              <tbody>
                {items.map((a) => (
                  <AgentRow key={a.id} {...rowProps(a)} />
                ))}
              </tbody>
            </table>
          </div>
          {items.length === 0 ? (
            <p className="m-0 border-t border-line-soft px-5 py-5 text-center text-ink-muted">{followUpEmpty(list)}</p>
          ) : null}
          {total > items.length ? (
            <div className="border-t border-line-soft px-5 py-3">
              <Button variant="secondary" onClick={() => setShown((n) => n + FOLLOW_UP_PAGE)}>
                Show {formatCount(Math.min(FOLLOW_UP_PAGE, total - items.length))} more
              </Button>
            </div>
          ) : null}
        </>
      ) : !error ? (
        <p className="m-0 border-t border-line-soft px-5 py-5 text-center text-ink-muted">Loading…</p>
      ) : null}
    </Panel>
  );
}
