"use client";

import Link from "next/link";
import { useCallback, useState } from "react";
import { Notice } from "@/components/ui";
import {
  ARCHIVO,
  BottomBar,
  CARD,
  H2,
  LiveBadge,
  MONO,
  PILL,
  PhoneSignOut,
  SeverityPill,
  ShareBar,
  Sidebar,
  SUB,
  TestBadge,
  usePoll,
  type NavItem,
} from "@/components/executive/exec-ui";
import { api, ApiError } from "@/lib/api/client";
import {
  EXEC_HOME,
  FIGURES_NOTE,
  POLL_MS,
  STANDING_TONE,
  count,
  incidentHref,
  lagosTime,
  longDate,
  percent,
  raceHref,
  signed,
  testLabel,
  twoPartyShare,
  type ExecLeadership,
} from "@/lib/executive/executive";

type Show = "open" | "critical" | "resolved";

/**
 * Party leadership (spec 8.24, approved design "Party leadership · all
 * races"): every race of the day in progress, closest first within each
 * election. Executives who follow everything only (the API says 403 to one
 * limited to a race).
 */
export function LeadershipView() {
  const [data, setData] = useState<ExecLeadership | null>(null);
  const [error, setError] = useState<{ status: number; message: string } | null>(null);
  const [show, setShow] = useState<Show>("open");

  const load = useCallback(() => {
    api<ExecLeadership>("/exec/leadership")
      .then((d) => {
        setData(d);
        setError(null);
      })
      .catch((e) => setError({ status: e instanceof ApiError ? e.status : 0, message: e instanceof Error ? e.message : String(e) }));
  }, []);
  usePoll(load, POLL_MS, "leadership");

  if (error && !data) {
    return (
      <main id="main-content" className="flex flex-col gap-4 p-4">
        <Notice tone={error.status === 403 ? "warning" : "error"}>
          {error.status === 403 ? "Party leadership is for executives who follow every race." : error.message}
        </Notice>
        <Link href={EXEC_HOME} className="min-h-11 text-[15px] font-bold text-[#0c2d52]">
          Back to your race
        </Link>
      </main>
    );
  }
  if (!data) return <p role="status" className="p-4 text-[15px] text-[#5b6576]">Loading…</p>;

  const items: NavItem[] = [
    { key: "all", label: "All races", onClick: () => window.scrollTo({ top: 0, behavior: "smooth" }) },
    ...data.groups.map((g) => ({
      key: g.election_id,
      label: testLabel(g.type_label, g.is_test),
      onClick: () => document.getElementById(`g-${g.election_id}`)?.scrollIntoView({ behavior: "smooth" }),
      badge: <span className={`${MONO} text-[12px] text-[#8ea2bd]`}>{g.rows.length}</span>,
    })),
    {
      key: "incidents",
      label: "Incidents",
      onClick: () => document.getElementById("l-inc")?.scrollIntoView({ behavior: "smooth" }),
      badge: data.incidents.counts.open ? (
        <span className={`${MONO} rounded-full bg-[#c53030] px-2 py-px text-[11px] text-white`}>{data.incidents.counts.open} open</span>
      ) : null,
    },
    { key: "race", label: "One race", href: EXEC_HOME },
  ];
  const incidents = data.incidents.items.filter((i) =>
    show === "open" ? i.status !== "resolved" : show === "critical" ? i.severity === "critical" : i.status === "resolved",
  );
  // Every day shown (a TEST day can be in progress beside the real one).
  const dates = [...new Set(data.groups.map((g) => g.rows[0]?.race.date).filter((d): d is string => Boolean(d)))];
  const tiles = [
    { label: "Ahead", n: data.ahead, note: data.races === 1 ? "race" : "races", bg: "#0a1f3a", fg: "#ffffff", line: "#0a1f3a" },
    { label: "Too close to call", n: data.close, note: "margin under 1 point", bg: "#fef3c7", fg: "#8a4b00", line: "#f3dfa0" },
    { label: "Behind", n: data.behind, note: data.behind === 1 ? "race" : "races", bg: "#ffffff", fg: "#2d3748", line: "#e6e2d8" },
    { label: "Critical incidents open", n: data.critical_open, note: "not resolved", bg: "#fde8e8", fg: "#b42318", line: "#f6caca" },
  ];

  return (
    <div className="flex min-h-screen">
      <Sidebar
        active="all"
        card={
          <div className="rounded-2xl border border-white/10 bg-white/[.07] p-3">
            <span className="block text-[11px] font-semibold text-[#9fb1c9]">Party leadership</span>
            <span className="block text-[14px] font-extrabold">All races</span>
          </div>
        }
        items={items}
      />
      <main id="main-content" className="flex min-w-0 flex-1 flex-col gap-5 px-3.5 pb-28 pt-4 lg:px-8 lg:pb-10 lg:pt-6">
        {error ? <Notice tone="warning">Could not refresh: {error.message}</Notice> : null}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-col gap-0.5">
            <h1 className="m-0 flex flex-wrap items-center gap-3 text-[26px] font-black tracking-[-0.03em] lg:text-[32px]" style={ARCHIVO}>
              {data.headline}
              {data.includes_test ? <TestBadge /> : null}
            </h1>
            <span className={SUB}>
              {dates.length ? `${dates.map(longDate).join(" and ")} · ` : ""}
              {data.groups.map((g) => testLabel(g.type_label, g.is_test)).join(", ") || "No election day in progress"}
            </span>
          </div>
          <LiveBadge at={data.updated_at} />
        </div>

        <div className="grid grid-cols-2 gap-3.5 lg:grid-cols-4">
          {tiles.map((t) => (
            <div key={t.label} className="flex flex-col gap-1 rounded-[20px] border px-[18px] py-4" style={{ background: t.bg, borderColor: t.line }}>
              <span className="text-[13px] font-bold" style={{ color: t.fg }}>
                {testLabel(t.label, data.includes_test)}
              </span>
              <span className={`${MONO} text-[40px] font-semibold leading-none`} style={{ color: t.fg }}>
                {count(t.n)}
              </span>
              <span className="text-[12px] opacity-85" style={{ color: t.fg }}>
                {t.note}
              </span>
            </div>
          ))}
        </div>

        <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_360px]">
          <section aria-labelledby="l-races" className={`${CARD} flex flex-col px-4 pb-2 pt-5 lg:px-6`}>
            <div className="flex flex-wrap items-baseline justify-between gap-2 pb-1.5">
              <h2 id="l-races" className={H2} style={ARCHIVO}>
                Every race
              </h2>
              <span className={SUB}>closest first within each election · bar shows two-party share, line at 50%</span>
            </div>
            {!data.groups.length ? <p className="m-0 py-3 text-[14px] text-[#5b6576]">No election day is in progress.</p> : null}
            {data.groups.map((g) => (
              <div key={g.election_id} id={`g-${g.election_id}`} className="flex scroll-mt-4 flex-col">
                <span className="flex items-center gap-2 pb-1.5 pt-4 text-[12px] font-extrabold text-[#5b6576]">
                  {testLabel(g.type_label, g.is_test)}
                </span>
                {g.rows.map((r) => {
                  const tone = STANDING_TONE[r.standing];
                  const share = twoPartyShare(r.our_votes, r.rival_votes);
                  return (
                    <Link
                      key={r.race.area_id}
                      href={raceHref(r.race)}
                      className="grid min-h-[52px] grid-cols-[minmax(0,1fr)_auto_72px] items-center gap-x-3 gap-y-1.5 border-t border-[#efece4] py-2 text-[#0e1726] no-underline lg:grid-cols-[minmax(0,1.3fr)_110px_minmax(0,1.2fr)_92px_96px] lg:gap-4"
                    >
                      <span className="flex min-w-0 items-center gap-2 truncate text-[15px] font-extrabold">
                        {r.race.is_test ? <TestBadge /> : null}
                        <span className="truncate">{r.race.area_name}</span>
                      </span>
                      <span className={`${PILL} justify-self-start`} style={{ background: tone.bg, color: tone.fg }}>
                        {r.standing_label}
                      </span>
                      <span className={`${MONO} text-right text-[15px] font-semibold lg:order-4`} style={{ color: tone.fg }}>
                        {r.margin === null || r.approved === 0 ? "–" : signed(r.margin)}
                      </span>
                      <span className="col-span-2 lg:order-3 lg:col-span-1">
                        <ShareBar share={r.approved ? share : null} height={10} />
                      </span>
                      <span className={`${MONO} text-right text-[13px] text-[#5b6576] lg:order-5`}>{percent(r.approved, r.units)} in</span>
                    </Link>
                  );
                })}
              </div>
            ))}
          </section>

          <section id="l-inc" aria-labelledby="l-inc-h" className={`${CARD} flex scroll-mt-4 flex-col px-5 pb-2 pt-4`}>
            <div className="flex items-center justify-between">
              <h2 id="l-inc-h" className={H2} style={ARCHIVO}>
                Incidents, all races
              </h2>
              <span className={SUB}>
                <span className={MONO}>{count(data.incidents.total)}</span> today
              </span>
            </div>
            <div className="flex flex-wrap gap-1.5 pb-1.5 pt-3" role="group" aria-label="Show">
              {(
                [
                  ["open", `Open ${data.incidents.counts.open}`, "bg-[#eeede8] text-[#2d3748]"],
                  ["critical", `Critical ${data.incidents.counts.critical}`, "bg-[#fde8e8] text-[#b42318]"],
                  ["resolved", `Resolved ${data.incidents.counts.resolved}`, "bg-[#eeede8] text-[#4a5568]"],
                ] as const
              ).map(([key, label, cls]) => (
                <button
                  key={key}
                  type="button"
                  aria-pressed={show === key}
                  onClick={() => setShow(key)}
                  className={`${PILL} min-h-11 !px-3.5 ${show === key ? "bg-[#0e1726] text-white" : cls}`}
                >
                  {label}
                </button>
              ))}
            </div>
            {incidents.map((i) => (
              <Link
                key={i.id}
                href={incidentHref(i.id)}
                className="flex min-h-11 flex-col gap-1 border-t border-[#efece4] py-3 text-[#0e1726] no-underline"
              >
                <span className="flex items-center justify-between gap-2">
                  <span className="flex items-center gap-1.5">
                    <SeverityPill item={i} />
                    {i.is_test ? <TestBadge /> : null}
                  </span>
                  <span className={`${MONO} text-[12px] text-[#5b6576]`}>{lagosTime(i.received_at)}</span>
                </span>
                <span className="text-[14px] font-extrabold">{i.title}</span>
                <span className="text-[12px] text-[#5b6576]">{i.place}</span>
              </Link>
            ))}
            {!incidents.length ? <p className="m-0 border-t border-[#efece4] py-3 text-[14px] text-[#5b6576]">None.</p> : null}
          </section>
        </div>
        <p className="m-0 text-[12px] text-[#5b6576] lg:hidden">{FIGURES_NOTE}</p>
        <PhoneSignOut />
      </main>
      <div className="fixed inset-x-0 bottom-0 lg:hidden">
        <BottomBar
          active="all"
          items={[
            { key: "all", label: "All races", onClick: () => window.scrollTo({ top: 0, behavior: "smooth" }) },
            { key: "incidents", label: "Incidents", onClick: () => document.getElementById("l-inc")?.scrollIntoView({ behavior: "smooth" }) },
            { key: "race", label: "One race", href: EXEC_HOME },
          ]}
        />
      </div>
    </div>
  );
}
