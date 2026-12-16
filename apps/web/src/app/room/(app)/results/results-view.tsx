"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { api } from "@/lib/api/client";
import { ElectionPickerView, useElectionDays } from "@/components/election-picker";
import { DemoBanner, LoadState, Mono, Panel } from "@/components/results";
import { Badge, Button, Notice } from "@/components/ui";
import { cn } from "@/lib/cn";
import { areaName } from "@/lib/format/area";
import { formatCount } from "@/lib/format/number";
import {
  areaInView,
  areaStatus,
  cardLine,
  locatedHref,
  locatePath,
  notInElectionLine,
  type Located,
  count,
  coveringLine,
  publishArea,
  waitingLine,
  waitingQueueHref,
  groupByState,
  lagosTime,
  percent,
  placeName,
  resultsHref,
  resultsPath,
  share,
  shortDate,
  sortAreas,
  subtitle,
  totalRow,
  withinOf,
  type ChildArea,
  type Figures,
  type Order,
  type ResultsArea,
} from "@/lib/results/national";
import { puStatus, type PuRow } from "@/lib/results/summary";
import { usePolled } from "@/lib/results/use-summary";
import { areaPublishPath, puHref, type AreaPublish } from "@/lib/review/review";
import { useMe } from "../room-session";

const TH = "whitespace-nowrap px-3 py-3 text-left text-xs font-bold uppercase tracking-[0.4px] text-ink-muted border-b border-line";
const TD = "px-3 py-2.5 border-t border-line-soft";
const NUM = `${TD} text-right font-mono whitespace-nowrap`;
const LINK = "font-bold text-brand underline-offset-2 hover:underline";
// The first column stays put while the table scrolls sideways on a phone.
const STICKY = "sticky left-0 z-[1] min-w-[170px] bg-surface";

export function ResultsView() {
  const params = useSearchParams();
  const router = useRouter();
  const electionParam = params.get("election");
  const within = params.getAll("within");
  const picker = useElectionDays(electionParam);
  const tab = picker.tab;
  const view = usePolled<ResultsArea>(tab ? resultsPath(tab.id, within) : null);
  // A publish changes the rows: ask again at once.
  const refresh = () => view.reload?.();
  const me = useMe();
  const mayPublish = me.role === "admin" || me.role === "super_admin";
  const v = view.data;
  const [order, setOrder] = useState<Order>("attention");

  // A coordinator asked for an area above (or beside) their own: show theirs, and say so in the URL.
  useEffect(() => {
    if (v?.moved_home && tab) router.replace(resultsHref(tab.id, withinOf(v.crumbs)));
  }, [v, tab, router]);

  const go = (election: string, w: string[] = []) => router.push(resultsHref(election, w));
  // "Not in this election" after a tab or link moved to the nearest level that is.
  // Shown only while the screen is still where the tab led.
  const [moved, setMoved] = useState<{ text: string; key: string } | null>(null);

  // Election tabs keep the area: the same one in the other election, or the nearest level above it.
  const pick = async (id: string) => {
    const at = v ? areaInView(v.crumbs) : null;
    setMoved(null);
    if (!at || !v) return go(id);
    const from = placeName(at.level, v.crumbs[v.crumbs.length - 1].name, areaName);
    const name = picker.days?.flatMap((d) => d.elections).find((e) => e.id === id)?.name ?? "this election";
    try {
      const l = await api<Located>(locatePath(id, at.level, at.id));
      if (!l.same && !l.pu_code) setMoved({ text: notInElectionLine(from, l, name), key: `${id}|${l.within.join("|")}` });
      router.push(locatedHref(l));
    } catch {
      go(id);
    }
  };

  // A link naming only an area (?area=level:id, e.g. from a polling-unit page): find its path here.
  const areaParam = params.get("area");
  useEffect(() => {
    if (!areaParam || !tab || within.length) return;
    const [level, id] = areaParam.split(":");
    let stop = false;
    api<Located>(locatePath(tab.id, level, id)).then(
      (l) => !stop && router.replace(resultsHref(tab.id, l.within)),
      () => !stop && router.replace(resultsHref(tab.id)),
    );
    return () => {
      stop = true;
    };
  }, [areaParam, tab, within.length, router]);
  const here = v ? withinOf(v.crumbs) : within;
  const open = (c: { level: string; id: string }) => (tab ? resultsHref(tab.id, [...here, `${c.level}:${c.id}`]) : "#");
  const parentShare = v ? share(v.area) : 0;
  const homeDepth = v?.home ? v.home.length : 0;
  const last = v ? v.crumbs[v.crumbs.length - 1] : null;
  const title = !v || !last || v.level === "nigeria" ? `${tab?.type_label ?? "Results"} · Nigeria` : placeName(v.level, last.name, areaName);

  return (
    <>
      <DemoBanner />
      <main id="main-content" className="flex flex-1 flex-col gap-5 px-4 pb-10 pt-6 md:px-8">
        {picker.days && picker.days.length === 0 ? <Notice tone="info">No elections are set up yet.</Notice> : null}
        <ElectionPickerView
          state={picker}
          onPick={(id) => void pick(id)}
          aside={
            v?.latest_result_at ? (
              <p className="m-0 text-[14px] text-ink-secondary">
                Latest result <Mono className="text-ink">{lagosTime(v.latest_result_at)}</Mono>
              </p>
            ) : null
          }
        />

        {v ? (
          <nav aria-label="Where you are" className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
            {v.crumbs.map((c, i) => {
              const name = c.level === "nigeria" ? "Nigeria" : placeName(c.level, c.name, areaName);
              const isLast = i === v.crumbs.length - 1;
              const linkable = !isLast && i >= homeDepth;
              return (
                <span key={`${c.level}-${c.id ?? "ng"}`} className="flex items-center gap-2">
                  {i > 0 ? <span aria-hidden="true" className="text-ink-muted">›</span> : null}
                  {linkable && tab ? (
                    <Link href={resultsHref(tab.id, withinOf(v.crumbs.slice(0, i + 1)))} className={LINK}>{name}</Link>
                  ) : (
                    <span aria-current={isLast ? "page" : undefined} className={isLast ? "font-bold" : "text-ink-secondary"}>{name}</span>
                  )}
                </span>
              );
            })}
          </nav>
        ) : null}

        {moved && moved.key === `${electionParam}|${within.join("|")}` ? <Notice tone="info">Not in this election. {moved.text}</Notice> : null}
        {view.error && v ? <Notice tone="warning">Could not refresh the figures: {view.error}</Notice> : null}
        <LoadState loading={Boolean(tab) && !v} error={view.error}>
          {v && tab ? (
            <>
              <header className="flex flex-col gap-1.5">
                <h1 className="m-0 font-display text-[30px] leading-tight tracking-[-0.6px] md:text-[38px]">{title}</h1>
                <p className="m-0 text-[15px] text-ink-secondary">{subtitle(v, shortDate(v.election_date))}</p>
              </header>

              <Tiles f={v.area} queue={waitingQueueHref(tab.id, v.crumbs)} />

              {mayPublish && publishArea(v) ? <BulkPublish v={v} onDone={refresh} /> : null}

              {v.child_level === "polling_unit" ? (
                <PuTable v={v} mayPublish={mayPublish} onChanged={refresh} />
              ) : v.child_level === "lga" || v.child_level === "ward" ? (
                <AreaTable v={v} title={title} open={open} parentShare={parentShare} />
              ) : (
                <Cards v={v} order={order} setOrder={setOrder} open={open} parentShare={parentShare} />
              )}
            </>
          ) : null}
        </LoadState>

        <p className="m-0 border-t border-line pt-4 text-[13px] text-ink-muted">
          Every figure is agent-reported and room-approved, not an official INEC result. Votes count approved results only,
          each polling unit once, and always say how many polling units they cover.
        </p>
      </main>
    </>
  );
}

function Tiles({ f, queue }: { f: Figures; queue: string }) {
  const notIn = f.polling_units - f.reported - f.rejected;
  const tiles = [
    {
      label: "Results in",
      value: f.reported,
      note: `${percent(f.reported, f.polling_units)} of ${formatCount(f.polling_units)} · ${formatCount(notIn)} not in yet` +
        (f.rejected > 0 ? ` · ${formatCount(f.rejected)} rejected` : ""),
      tone: "",
      href: null as string | null,
    },
    {
      label: "Approved, in the totals",
      value: f.approved ?? 0,
      note: coveringLine(f),
      tone: "",
      href: null,
    },
    {
      label: "Waiting for approval",
      value: f.waiting ?? 0,
      note: `${formatCount(f.flagged)} flagged · not in the totals`,
      tone: (f.waiting ?? 0) > 0 ? "text-st-flag-fg" : "",
      href: queue,
    },
    { label: "Act now escalations", value: f.act_now, note: "open at the legal desk", tone: f.act_now > 0 ? "text-alert-fg" : "", href: null },
  ];
  return (
    <>
      <ul aria-label="Summary" className="m-0 grid list-none grid-cols-2 gap-3 p-0 lg:grid-cols-4">
        {tiles.map((t) => (
          <li key={t.label} className="flex min-w-0 flex-col gap-1 rounded-2xl border border-line bg-surface px-4 py-3.5">
            <span className="text-[13px] font-bold text-ink-secondary">{t.label}</span>
            <Mono className={cn("text-[26px] leading-tight", t.tone)}>{formatCount(t.value)}</Mono>
            <span className="text-[13px] text-ink-muted">{t.note}</span>
            {t.href ? (
              <Link href={t.href} className={cn(LINK, "mt-auto inline-flex min-h-11 items-center text-[14px]")}>
                Open the review queue <span aria-hidden="true">&nbsp;›</span>
              </Link>
            ) : null}
          </li>
        ))}
      </ul>
      <WaitingNote f={f} queue={queue} />
    </>
  );
}

/** The line beside every room total: how many results are not counted yet. */
export function WaitingNote({ f, queue, className }: { f: Pick<Figures, "waiting">; queue: string; className?: string }) {
  if (!(f.waiting > 0)) return null;
  return (
    <p className={cn("m-0 text-[14px] text-st-flag-fg", className)}>
      <strong>{waitingLine(f)}</strong>, not in these totals.{" "}
      <Link href={queue} className={LINK}>Review them</Link>
    </p>
  );
}

function BulkPublish({ v, onDone }: { v: ResultsArea; onDone: () => void }) {
  const area = publishArea(v);
  const [preview, setPreview] = useState<AreaPublish | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [done, setDone] = useState<AreaPublish | null>(null);
  if (!area) return null;
  const where = `${areaName(area.name)} ${area.level === "ward" ? "ward" : "LGA"}`;

  async function ask() {
    setBusy(true);
    setProblem(null);
    setDone(null);
    try {
      setPreview(await api<AreaPublish>(areaPublishPath(v.election.id, area!.level, area!.id)));
    } catch (e) {
      setProblem(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function confirm() {
    setBusy(true);
    setProblem(null);
    try {
      const r = await api<AreaPublish>("/results-publishing/area", {
        method: "POST",
        json: { election_id: v.election.id, area_level: area!.level, area_id: area!.id },
      });
      setDone(r);
      setPreview(null);
      onDone();
    } catch (e) {
      setProblem(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Panel label="Publishing" className="flex flex-col gap-3 px-5 py-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="m-0 text-[14px] text-ink-secondary">
          Party agents see only approved and published results on the live site, and only while the election is switched on.
        </p>
        {preview ? null : (
          <Button variant="secondary" disabled={busy} onClick={() => void ask()}>
            Publish all approved here…
          </Button>
        )}
      </div>
      {preview ? (
        <div role="alertdialog" aria-label="Confirm publishing" className="flex flex-col gap-3 rounded-xl border-[1.5px] border-ink px-4 py-3">
          {preview.unpublished === 0 ? (
            <p className="m-0 text-[15px]">
              Nothing to publish in {where}: <Mono>{formatCount(preview.approved)}</Mono> approved, all already published.
            </p>
          ) : (
            <p className="m-0 text-[15px]">
              Publish <strong><Mono>{formatCount(preview.unpublished)}</Mono> approved {preview.unpublished === 1 ? "result" : "results"}</strong> in{" "}
              {where} to the live site? ({formatCount(preview.approved - preview.unpublished)} of {formatCount(preview.approved)} approved are
              already published.)
            </p>
          )}
          <div className="flex flex-wrap gap-3">
            {preview.unpublished > 0 ? (
              <Button disabled={busy} onClick={() => void confirm()}>
                Publish {formatCount(preview.unpublished)}
              </Button>
            ) : null}
            <Button variant="secondary" disabled={busy} onClick={() => setPreview(null)}>
              Cancel
            </Button>
          </div>
        </div>
      ) : null}
      {done ? (
        <Notice tone="ok">
          Published {formatCount(done.published_now)} {done.published_now === 1 ? "result" : "results"} in {where}.
        </Notice>
      ) : null}
      {problem ? <Notice tone="error">{problem}</Notice> : null}
    </Panel>
  );
}

function Bar({ f }: { f: Figures }) {
  return (
    <span aria-hidden="true" className="block h-1.5 w-full overflow-hidden rounded-full bg-line">
      <span className="block h-full bg-brand" style={{ width: `${Math.min(100, share(f) * 100)}%` }} />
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
  order,
  setOrder,
  open,
  parentShare,
}: {
  v: ResultsArea;
  order: Order;
  setOrder: (o: Order) => void;
  open: (c: ChildArea) => string;
  parentShare: number;
}) {
  const path = v.path.map((p) => p.level);
  const groups = groupByState(sortAreas(v.children, order, parentShare));
  const grouped = groups.length > 0 && groups[0].state !== null;
  const noun = count(2, v.child_level).replace(/^2 /, "");
  const mutedFor = (state: string | null) => (grouped ? v.left_out.filter((m) => m.state_name === state) : v.left_out);
  return (
    <section aria-label={`${noun} in this area`} className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="m-0 text-base font-extrabold">
          {noun[0].toUpperCase() + noun.slice(1)} <Mono className="text-ink-muted">· {formatCount(v.children.length)}</Mono>
        </h2>
        <div role="group" aria-label="Order" className="flex gap-2">
          {([["attention", "Needs attention first"], ["az", "A–Z"]] as const).map(([key, label]) => (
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
              {label}
            </button>
          ))}
        </div>
      </div>
      {v.children.length === 0 && v.left_out.length === 0 ? (
        <p className="m-0 rounded-xl border border-line-soft px-4 py-5 text-center text-ink-muted">Nothing here votes in this election.</p>
      ) : null}
      {(groups.length ? groups : [{ state: null, rows: [] as ChildArea[] }]).map((g) => (
        <div key={g.state ?? "all"} className="flex flex-col gap-2.5">
          {g.state ? <h3 className="m-0 text-[13px] font-bold uppercase tracking-[0.6px] text-ink-muted">{areaName(g.state)}</h3> : null}
          <ul className="m-0 grid list-none grid-cols-1 gap-3 p-0 sm:grid-cols-[repeat(auto-fill,minmax(260px,1fr))]">
            {g.rows.map((c) => {
              const st = areaStatus(c.figures, parentShare);
              return (
                <li key={c.id} className="min-w-0">
                  <Link
                    href={open(c)}
                    className={cn(
                      "flex h-full flex-col gap-2.5 rounded-2xl bg-surface p-4 text-ink no-underline hover:bg-surface-sunken",
                      c.figures.act_now > 0 ? "border-2 border-alert" : "border border-line",
                    )}
                  >
                    <span className="flex items-start justify-between gap-2">
                      <span className="text-[17px] font-bold leading-snug">{areaName(c.name)}</span>
                      <Badge tone={st.tone}>{st.label}</Badge>
                    </span>
                    <span className="text-[13px] text-ink-muted">{cardLine(c, path)}</span>
                    <span className="flex items-baseline justify-between gap-2 text-[13px]">
                      <span className="text-ink-secondary">Results in · approved</span>
                      <Mono className="text-[14px]">
                        {formatCount(c.figures.reported)} · {formatCount(c.figures.approved ?? 0)} of {formatCount(c.figures.polling_units)}
                      </Mono>
                    </span>
                    <Bar f={c.figures} />
                    <span className="flex min-h-6 items-center gap-2">
                      {(c.figures.waiting ?? 0) > 0 ? <Badge tone="warning">{formatCount(c.figures.waiting)} waiting</Badge> : null}
                      {c.figures.act_now > 0 ? <Badge tone="danger">{formatCount(c.figures.act_now)} act now</Badge> : null}
                      {c.figures.rejected > 0 ? <Badge tone="none">{formatCount(c.figures.rejected)} rejected</Badge> : null}
                      <Chevron />
                    </span>
                  </Link>
                </li>
              );
            })}
            {mutedFor(g.state).map((m) => (
              <li key={m.id} className="flex min-w-0 flex-col gap-2 rounded-2xl border border-dashed border-line bg-surface-sunken p-4">
                <span className="flex items-start justify-between gap-2">
                  <span className="text-[17px] font-bold leading-snug text-ink-secondary">{areaName(m.name)}</span>
                  <Badge tone="none">Left out</Badge>
                </span>
                <span className="text-[13px] text-ink-muted">{m.reason}</span>
              </li>
            ))}
          </ul>
        </div>
      ))}
      {grouped
        ? v.left_out
            .filter((m) => !groups.some((g) => g.state === m.state_name))
            .map((m) => (
              <p key={m.id} className="m-0 text-[13px] text-ink-muted">
                {areaName(m.name)} ({m.state_name ? areaName(m.state_name) : ""}): left out. {m.reason}
              </p>
            ))
        : null}
      {v.not_contested.length ? (
        <p className="m-0 text-[14px] text-ink-secondary">
          No {v.election.type_label.toLowerCase()} election on this day in:{" "}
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

function StatusCell({ f, parentShare }: { f: Figures; parentShare: number }) {
  const st = areaStatus(f, parentShare);
  return (
    <span className="flex flex-wrap gap-1.5">
      {f.act_now > 0 ? <Badge tone="danger">{formatCount(f.act_now)} act now</Badge> : <Badge tone={st.tone}>{st.label}</Badge>}
      {f.rejected > 0 ? <Badge tone="none">{formatCount(f.rejected)} rejected</Badge> : null}
    </span>
  );
}

function AreaTable({
  v,
  title,
  open,
  parentShare,
}: {
  v: ResultsArea;
  title: string;
  open: (c: ChildArea) => string;
  parentShare: number;
}) {
  const lgas = v.child_level === "lga";
  const rows = [...v.children].sort((a, b) => a.name.localeCompare(b.name));
  const total = totalRow(rows);
  const heading = `${lgas ? "LGAs" : "Wards"} in ${title}`;
  return (
    <Panel label={heading} className="overflow-hidden">
      <div className="flex flex-col gap-1 px-5 pb-3 pt-4">
        <h2 className="m-0 text-base font-extrabold">{heading}</h2>
        <p className="m-0 text-[13px] text-ink-muted">
          Votes are agent-reported and count approved results only. Each unit counted once.
        </p>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[720px] border-collapse text-sm">
          <thead className="bg-surface-sunken">
            <tr>
              <th scope="col" className={cn(TH, STICKY, "bg-surface-sunken")}>{lgas ? "LGA" : "Ward"}</th>
              <th scope="col" className={cn(TH, "text-right")}>Results in</th>
              <th scope="col" className={cn(TH, "text-right")}>Approved</th>
              <th scope="col" className={TH}>Status</th>
              {v.parties.map((p) => (
                <th key={p.code} scope="col" className={cn(TH, "text-right")} title={p.name}>
                  {p.code === "OTHERS" ? "All other parties" : p.code}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <th scope="row" className={cn(STICKY, "border-t border-line-soft p-0 text-left font-medium")}>
                  {/* The whole cell opens the area (at least 44 px tall). */}
                  <Link
                    href={open(r)}
                    aria-label={`${areaName(r.name)}: open its ${lgas ? "wards" : "polling units"}`}
                    className="group flex min-h-11 flex-col justify-center gap-0.5 px-3 py-2.5 no-underline hover:bg-surface-sunken"
                  >
                    <span className="font-bold text-brand underline-offset-2 group-hover:underline">
                      {areaName(r.name)} <span aria-hidden="true">›</span>
                    </span>
                    <span className="text-[12px] text-ink-muted">
                      {lgas && r.below !== null ? count(r.below, "ward") : count(r.figures.polling_units, "polling_unit")}
                      {r.partial ? " · part of LGA" : ""}
                    </span>
                  </Link>
                </th>
                <td className={NUM}>{formatCount(r.figures.reported)} of {formatCount(r.figures.polling_units)}</td>
                <td className={NUM}>
                  {formatCount(r.figures.approved ?? 0)}
                  {(r.figures.waiting ?? 0) > 0 ? <span className="block text-[12px] text-st-flag-fg">{formatCount(r.figures.waiting)} waiting</span> : null}
                </td>
                <td className={TD}><StatusCell f={r.figures} parentShare={parentShare} /></td>
                {v.parties.map((p) => (
                  <td key={p.code} className={NUM}>{formatCount(r.figures.totals[p.code] ?? 0)}</td>
                ))}
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr className="font-bold">
              <th scope="row" className={cn(TD, STICKY, "border-t-2 border-line text-left")}>
                Total · {count(rows.length, v.child_level)}
              </th>
              <td className={cn(NUM, "border-t-2 border-line")}>{formatCount(total.reported)} of {formatCount(total.polling_units)}</td>
              <td className={cn(NUM, "border-t-2 border-line")}>{formatCount(total.approved)}</td>
              <td className={cn(TD, "border-t-2 border-line")} />
              {v.parties.map((p) => (
                <td key={p.code} className={cn(NUM, "border-t-2 border-line")}>{formatCount(total.totals[p.code] ?? 0)}</td>
              ))}
            </tr>
          </tfoot>
        </table>
      </div>
    </Panel>
  );
}

function PuTable({ v, mayPublish, onChanged }: { v: ResultsArea; mayPublish: boolean; onChanged: () => void }) {
  // What this screen just did, until the next load says so too.
  const [live, setLive] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [seen, setSeen] = useState(v);
  if (seen !== v) {
    setSeen(v);
    setLive({});
  }

  async function toggle(resultId: string, on: boolean) {
    setBusy(resultId);
    setProblem(null);
    try {
      await api(`/results/${resultId}/${on ? "publish" : "unpublish"}`, { method: "POST", json: {} });
      setLive((m) => ({ ...m, [resultId]: on }));
      onChanged();
    } catch (e) {
      setProblem(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  }

  return (
    <Panel label="Polling units" className="overflow-hidden">
      <div className="flex flex-col gap-1 px-5 pb-3 pt-4">
        <h2 className="m-0 text-base font-extrabold">Polling units · {formatCount(v.children.length)}</h2>
        <p className="m-0 text-[13px] text-ink-muted">
          Open a polling unit to see its photo, figures and checks. Only approved results are in the totals; a dash means
          not in yet, waiting for approval, or rejected.
        </p>
      </div>
      {problem ? <Notice tone="error" className="mx-5 mb-3">{problem}</Notice> : null}
      <div className="overflow-x-auto">
        <table className="w-full min-w-[920px] border-collapse text-sm">
          <thead className="bg-surface-sunken">
            <tr>
              <th scope="col" className={cn(TH, STICKY, "bg-surface-sunken")}>Polling unit</th>
              <th scope="col" className={TH}>Status</th>
              <th scope="col" className={TH}>Version</th>
              <th scope="col" className={TH}>Live site</th>
              {v.parties.map((p) => (
                <th key={p.code} scope="col" className={cn(TH, "text-right")} title={p.name}>
                  {p.code === "OTHERS" ? "All other parties" : p.code}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {v.children.map((r) => {
              const st = puStatus({ status: r.status ?? "not_reported", status_label: "" } as PuRow);
              const inTotals = r.status === "checked"; // in the votes: approved only
              const published = r.result_id && r.result_id in live ? live[r.result_id] : Boolean(r.published);
              return (
                <tr key={r.id}>
                  <th scope="row" className={cn(TD, STICKY, "text-left font-medium")}>
                    <span className="flex flex-col gap-0.5">
                      <Link href={puHref(r.code, v.election.id)} className={cn(LINK, "whitespace-nowrap font-mono text-[13px]")}>{r.code}</Link>
                      <span className="text-[12px] text-ink-muted">{r.name}</span>
                    </span>
                  </th>
                  <td className={TD}>
                    <span className="flex flex-wrap gap-1.5">
                      <span className={cn("whitespace-nowrap rounded-full px-2.5 py-1 text-xs font-bold", st.badgeClassName)}>{st.label}</span>
                      {r.figures.act_now > 0 ? <Badge tone="danger">Act now</Badge> : null}
                    </span>
                  </td>
                  <td className={cn(TD, "font-mono")}>{r.version_number ? `v${r.version_number}` : "—"}</td>
                  <td className={TD}>
                    {!inTotals || !r.result_id ? (
                      <span className="text-[13px] text-ink-muted">{r.status === "rejected" || !r.result_id ? "—" : "Approve first"}</span>
                    ) : (
                      <span className="flex flex-wrap items-center gap-2">
                        <Badge tone={published ? "ok" : "none"}>{published ? "Published" : "Not published"}</Badge>
                        {mayPublish ? (
                          <button
                            type="button"
                            disabled={busy === r.result_id}
                            onClick={() => void toggle(r.result_id as string, !published)}
                            aria-label={`${published ? "Unpublish" : "Publish"} ${r.code}`}
                            className="min-h-11 rounded-xl border-[1.5px] border-line px-3 text-[13px] font-bold text-ink disabled:opacity-60"
                          >
                            {published ? "Unpublish" : "Publish"}
                          </button>
                        ) : null}
                      </span>
                    )}
                  </td>
                  {v.parties.map((p) => (
                    <td key={p.code} className={NUM}>{inTotals ? formatCount(r.figures.totals[p.code] ?? 0) : "—"}</td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
