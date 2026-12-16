"use client";

import { useState, type ReactNode } from "react";
import {
  STATUSES,
  STATUS_TEXT,
  count,
  dayDate,
  differsSentence,
  filterUnits,
  livePageHref,
  sameAreaRests,
  otherDayLabel,
  percent,
  share,
  signed,
  sortChildren,
  unitCardFigures,
  watClock,
  type AreaPage,
  type ChildSort,
  type Counts,
  type Crumb,
  type LiveEnvelope,
  type LiveIndex,
  type LiveStatus,
  type Tab,
  type UnitFilter,
  type UnitPage,
  type WardPage,
  type WardUnit,
} from "@/lib/live/site";

// Colours from the approved design (spec 8.20). INEC grey-blue, party agents
// blue, differences orange; no party colours anywhere.
const INK = "#0B1426";
const MUTED = "#56637A";
const INEC_BAR = "#B8C4D8";
const INEC_TEXT = "#3B475C";
const AGENT_BAR = "#3D5AFE";
const AGENT_BAND_BAR = "#6E8BFF";
const AGENT_TEXT = "#2F4BE0";
const DIFF_BAR = "#F08C00";
const DIFF_TEXT = "#9A4700";
const DIFF_BG = "#FFF0DB";

const STATUS_FILL: Record<LiveStatus, string> = {
  match: INK,
  differs: DIFF_BAR,
  waiting: AGENT_BAND_BAR,
  inec_only: INEC_BAR,
  not_in: "",
};

const NOTICE_STRONG = "Figures reported by party agents, not official results.";
const NOTICE_REST = "INEC's figures are as read from its IReV images. Only INEC's declaration is final.";

// --- Shared pieces ----------------------------------------------------------

function Logo({ base, small }: { base: string; small?: boolean }) {
  return (
    <a
      href={`${base}/`}
      data-live
      className="flex items-center gap-2.5 !text-white no-underline"
      aria-label="Voteneering Live, front page"
    >
      <span
        className={`grid place-items-center bg-[#3D5AFE] ${small ? "size-6 rounded-[6px]" : "size-7 rounded-[7px]"}`}
        aria-hidden="true"
      >
        <svg width={small ? 14 : 16} height={small ? 14 : 16} viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" strokeWidth="2.6">
          <path d="M4 12l5 5L20 6" />
        </svg>
      </span>
      <span className={`${small ? "text-[17px]" : "text-[19px]"} font-extrabold tracking-[-0.02em]`}>Voteneering</span>
      <span className="rounded-full bg-[#1C2A4A] px-2 py-[3px] text-[11px] font-bold text-[#A9BBFF] sm:text-[12px]">LIVE</span>
    </a>
  );
}

function Updated({ builtAt }: { builtAt: string | null }) {
  const clock = watClock(builtAt);
  if (!clock) return null;
  return (
    <p className="m-0 flex items-center gap-2.5 text-[13px] text-[#9FB0CC] sm:text-[14px]">
      <span className="pulse inline-block size-[9px] rounded-full bg-[#6E8BFF]" aria-hidden="true" />
      <span>
        Updated <span className="fig text-white">{clock}</span> WAT
      </span>
    </p>
  );
}

/** The dark headline band: logo, LIVE, the time, and whatever the page puts in it. */
export function Band({ base, builtAt, children }: { base: string; builtAt: string | null; children: ReactNode }) {
  return (
    <section className="band bg-[#0B1426] text-[#E8EEF8]">
      <div className="mx-auto max-w-[1160px] px-4 sm:px-7">
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[#22314F] py-3.5 sm:py-[18px]">
          <Logo base={base} />
          <Updated builtAt={builtAt} />
        </header>
        {children}
      </div>
    </section>
  );
}

/** The day's published elections as tabs, and a link to any other election day with something published. */
function Tabs({ data, base }: { data: LiveEnvelope; base: string }) {
  const tabs = data.election.tabs.filter((t) => t.published);
  const also = data.election.also ?? [];
  if (tabs.length < 2 && also.length === 0) return null;
  return (
    <div className="flex w-full flex-wrap items-center gap-x-4 gap-y-2 sm:w-auto">
      {tabs.length >= 2 && <ElectionTabs tabs={tabs} data={data} base={base} />}
      {also.length > 0 && (
        <p className="m-0 text-[14px] text-[#9FB0CC]">
          Also:{" "}
          {also.map((d, i) => (
            <span key={d.link}>
              {i > 0 && " · "}
              <a href={livePageHref(base, d.link)} data-live className="inline-flex min-h-11 items-center font-semibold !text-white underline underline-offset-2">
                {otherDayLabel(d)}
              </a>
            </span>
          ))}
        </p>
      )}
    </div>
  );
}

function ElectionTabs({ tabs, data, base }: { tabs: Tab[]; data: LiveEnvelope; base: string }) {
  return (
    <nav aria-label="Elections" className="flex w-full gap-1 rounded-[12px] bg-[#14213D] p-1 sm:w-auto">
      {tabs.map((t) => {
        const on = t.link === data.election.link;
        // The same area in the other election when it has it (the site walks up if not).
        const rests = sameAreaRests(data.page);
        return (
          <a
            key={t.link}
            href={livePageHref(base, t.link, rests[0])}
            data-live
            data-fallback={rests.slice(1).join(",")}
            aria-current={on ? "page" : undefined}
            className={`box-border flex min-h-11 flex-1 items-center justify-center rounded-[9px] px-2 py-2.5 text-center text-[14px] no-underline sm:flex-none sm:px-[18px] sm:text-[15px] ${
              on ? "bg-white font-bold !text-[#0B1426]" : "font-medium !text-[#C9D4E8] hover:!text-white"
            }`}
          >
            {t.label}
          </a>
        );
      })}
    </nav>
  );
}

function Crumbs({ crumbs, link, base, here }: { crumbs: Crumb[]; link: string; base: string; here: string }) {
  return (
    <nav aria-label="Where you are" className="flex flex-wrap gap-x-2 gap-y-1 text-[13px] text-[#9FB0CC] sm:text-[14px]">
      {crumbs.map((c) => (
        <span key={c.rest} className="flex gap-2">
          <a href={livePageHref(base, link, c.rest)} data-live className="!text-[#C9D4E8] underline-offset-2 hover:!text-white">
            {c.name}
          </a>
          <span aria-hidden="true">/</span>
        </span>
      ))}
      <span aria-current="page" className="font-semibold text-white">
        {here}
      </span>
    </nav>
  );
}

function Progress({ label, got, of, fill, big }: { label: string; got: number; of: number; fill: string; big: boolean }) {
  return (
    <div className="flex flex-col gap-[7px]">
      <div className="flex items-baseline justify-between gap-3 text-[13px] sm:text-[14px]">
        <span className="text-[#C9D4E8]">{label}</span>
        <span>
          <span className={`fig font-semibold text-white ${big ? "text-[18px] sm:text-[22px]" : ""}`}>{count(got)}</span>
          <span className="text-[#9FB0CC]">
            {" "}
            / <span className="fig">{count(of)}</span> units · {percent(got, of)}
          </span>
        </span>
      </div>
      <div className={`${big ? "h-2 rounded-[4px]" : "h-1.5 rounded-[3px]"} bg-[#1C2A4A]`} aria-hidden="true">
        <div className="h-full rounded-[inherit]" style={{ width: share(got, of), background: fill }} />
      </div>
    </div>
  );
}

function Coverage({ inecIn, agentsIn, units, big }: { inecIn: number; agentsIn: number; units: number; big: boolean }) {
  return (
    <div className={`flex flex-col ${big ? "gap-4" : "gap-2.5"}`}>
      <Progress label="INEC on IReV" got={inecIn} of={units} fill={INEC_BAR} big={big} />
      <Progress label="Party agents, checked" got={agentsIn} of={units} fill={AGENT_BAND_BAR} big={big} />
    </div>
  );
}

function BandNotice() {
  return (
    <p role="note" className="m-0 flex items-start gap-3 rounded-[12px] bg-[#14213D] px-[18px] py-3.5 text-[14px] leading-normal text-[#C9D4E8] sm:text-[15px]">
      <InfoIcon />
      <span>
        <strong className="text-white">{NOTICE_STRONG}</strong> {NOTICE_REST}
      </span>
    </p>
  );
}

function InfoIcon() {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#A9BBFF" strokeWidth="2" aria-hidden="true" className="mt-0.5 flex-none">
      <circle cx="12" cy="12" r="10" />
      <path d="M12 11v6M12 7.5v.5" />
    </svg>
  );
}

function LightNotice({ children }: { children?: ReactNode }) {
  return (
    <p role="note" className="m-0 bg-[#EEF2FF] px-4 py-3 text-[13px] leading-[1.45] text-[#1E2A44] sm:rounded-[12px] sm:text-[14px]">
      <strong>Reported by party agents, not official results.</strong>{" "}
      {children ?? "INEC's figures as read from IReV. Only INEC's declaration is final."}
    </p>
  );
}

export function Footer() {
  return (
    <div className="mx-auto max-w-[1160px] px-4 pb-14 sm:px-7">
      <footer className="flex flex-wrap gap-7 border-t border-[#E3E8F0] pt-7 text-[14px] leading-[1.6] text-[#56637A]">
        <div className="flex-[1_1_240px]">
          <p className="m-0 mb-1 font-bold text-[#0B1426]">Party agents</p>
          <p className="m-0">
            Result sheets photographed at each polling unit by party agents and checked by a reviewer against the photo.
            Each unit is counted once, from its latest checked figure.
          </p>
        </div>
        <div className="flex-[1_1_240px]">
          <p className="m-0 mb-1 font-bold text-[#0B1426]">INEC</p>
          <p className="m-0">
            Read from the result images INEC publishes on IReV. A unit whose image is not fully read yet shows as waiting.
          </p>
        </div>
        <div className="flex-[1_1_240px]">
          <p className="m-0 mb-1 font-bold text-[#0B1426]">Not official</p>
          <p className="m-0">Only INEC&apos;s declaration is final. live.voteneering.ng</p>
        </div>
      </footer>
    </div>
  );
}

function Chip({ difference }: { difference: number }) {
  if (difference === 0) return <span className="fig text-[#56637A]">Same</span>;
  return (
    <span className="fig whitespace-nowrap rounded-[8px] px-1.5 py-1 font-semibold sm:px-2.5" style={{ background: DIFF_BG, color: DIFF_TEXT }}>
      {signed(difference)}
    </span>
  );
}

function H2({ id, children }: { id: string; children: ReactNode }) {
  return (
    <h2 id={id} className="m-0 text-[22px] font-extrabold leading-[1.1] tracking-[-0.02em] sm:text-[30px]">
      {children}
    </h2>
  );
}

function electionLine(data: LiveEnvelope): string {
  return `${data.election.long_label} election · ${dayDate(data.election.day.date)}`;
}

// --- Election page: any area ------------------------------------------------

export function AreaView({ data, area, base }: { data: LiveEnvelope; area: AreaPage; base: string }) {
  const link = data.election.link;
  const crumbs = area.crumbs.slice(0, -1);
  return (
    <>
      <Band base={base} builtAt={data.built_at}>
        <div className="flex flex-col gap-[22px] pb-7 pt-5 sm:gap-[26px] sm:pb-8 sm:pt-9">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <Tabs data={data} base={base} />
            {crumbs.length > 0 && <Crumbs crumbs={crumbs} link={link} base={base} here={area.name} />}
          </div>
          <div className="flex flex-wrap items-end justify-between gap-7">
            <div className="flex flex-col gap-2">
              <p className="m-0 text-[14px] text-[#9FB0CC] sm:text-[15px]">{electionLine(data)}</p>
              <h1 className="m-0 text-[44px] font-black leading-[0.95] tracking-[-0.035em] text-white sm:text-[76px]">{area.name}</h1>
              {area.partial && <p className="m-0 text-[14px] text-[#9FB0CC]">Only the part of it in this constituency.</p>}
            </div>
            <div className="w-full sm:flex-[0_1_470px]">
              <Coverage inecIn={area.inec_in} agentsIn={area.agents_in} units={area.units} big />
            </div>
          </div>
          <BandNotice />
        </div>
      </Band>
      <main id="main-content" className="mx-auto flex max-w-[1160px] flex-col gap-12 px-4 pb-14 pt-9 sm:gap-14 sm:px-7 sm:pt-11">
        <Versus area={area} />
        <StatusSection counts={area.counts} units={area.units} />
        <ChildAreas area={area} link={link} base={base} />
      </main>
      <Footer />
    </>
  );
}

function Versus({ area }: { area: AreaPage }) {
  const v = area.versus;
  const top = Math.max(1, ...v.parties.flatMap((p) => [p.inec, p.agent]));
  return (
    <section aria-labelledby="cmp" className="flex flex-col gap-[18px]">
      <div className="flex flex-wrap items-end justify-between gap-3.5">
        <div className="flex flex-col gap-1.5">
          <H2 id="cmp">INEC beside party agents</H2>
          <p className="m-0 text-[15px] text-[#56637A]">
            {v.units === 0
              ? "No polling unit has a figure from both yet."
              : `Over the ${count(v.units)} polling ${v.units === 1 ? "unit" : "units"} where both have a figure, so both columns count the same units.`}
          </p>
        </div>
        <Legend />
      </div>
      <div className="overflow-x-auto">
        <table className="lt text-[15px] sm:min-w-[760px] sm:text-[16px]">
          <thead>
            <tr>
              <th scope="col" className="w-[17%]">Party</th>
              <th scope="col" className="w-[60%]">Votes</th>
              <th scope="col" className="w-[23%] !text-right">Difference</th>
            </tr>
          </thead>
          <tbody>
            {v.parties.map((p) => {
              const others = p.code === "OTHERS";
              return (
                <tr key={p.code}>
                  <th scope="row" className={others ? "text-[14px] font-semibold text-[#3B475C] sm:text-[15px]" : "text-[16px] font-extrabold sm:text-[18px]"}>
                    {p.label}
                  </th>
                  <td>
                    <div className="flex flex-col gap-1.5">
                      <PairBar value={p.inec} top={top} fill={INEC_BAR} text={INEC_TEXT} label="INEC" />
                      <PairBar value={p.agent} top={top} fill={AGENT_BAR} text={AGENT_TEXT} label="Party agents" strong />
                    </div>
                  </td>
                  <td className="!text-right">
                    <Chip difference={p.difference} />
                  </td>
                </tr>
              );
            })}
          </tbody>
          <tfoot>
            <tr>
              <th scope="row" className="text-[15px] font-bold">
                Total valid
              </th>
              <td>
                <div className="fig flex flex-wrap gap-x-4 gap-y-1 text-[16px] font-semibold sm:gap-x-7 sm:text-[18px]">
                  <span style={{ color: INEC_TEXT }}>
                    <span className="sr-only">INEC </span>
                    {count(v.total.inec)}
                  </span>
                  <span style={{ color: AGENT_TEXT }}>
                    <span className="sr-only">Party agents </span>
                    {count(v.total.agent)}
                  </span>
                </div>
              </td>
              <td className="!text-right">
                <Chip difference={v.total.difference} />
              </td>
            </tr>
          </tfoot>
        </table>
      </div>
    </section>
  );
}

function Legend() {
  return (
    <div className="flex gap-[18px] text-[14px] text-[#3B475C]">
      <span className="flex items-center gap-2">
        <span className="h-2 w-3.5 rounded-[2px]" style={{ background: INEC_BAR }} aria-hidden="true" />
        INEC (IReV)
      </span>
      <span className="flex items-center gap-2">
        <span className="h-2 w-3.5 rounded-[2px]" style={{ background: AGENT_BAR }} aria-hidden="true" />
        Party agents
      </span>
    </div>
  );
}

function PairBar({ value, top, fill, text, label, strong }: { value: number; top: number; fill: string; text: string; label: string; strong?: boolean }) {
  return (
    <div className="flex items-center gap-2 sm:gap-3">
      <div className="h-2.5 min-w-8 flex-1 rounded-[5px] bg-[#F0F3F8]" aria-hidden="true">
        <div className="h-full rounded-[5px]" style={{ width: share(value, top), background: fill }} />
      </div>
      <span className={`fig min-w-[60px] whitespace-nowrap text-right sm:w-[92px] ${strong ? "font-semibold" : ""}`} style={{ color: text }}>
        <span className="sr-only">{label} </span>
        {count(value)}
      </span>
    </div>
  );
}

function statusSummary(counts: Counts, units: number): string {
  return `${count(units)} polling units: ${STATUSES.map((s) => `${count(counts[s])} ${STATUS_TEXT[s].label.toLowerCase()}`).join(", ")}`;
}

function StatusSection({ counts, units }: { counts: Counts; units: number }) {
  return (
    <section aria-labelledby="st" className="flex flex-col gap-[18px]">
      <H2 id="st">Polling unit by polling unit</H2>
      <div role="img" aria-label={statusSummary(counts, units)} className="flex h-9 gap-[3px] overflow-hidden rounded-[10px] sm:h-11">
        {STATUSES.filter((s) => counts[s] > 0).map((s) => (
          <div key={s} className={s === "not_in" ? "not-in-fill" : ""} style={{ flex: counts[s], background: STATUS_FILL[s] || undefined }} />
        ))}
      </div>
      <div className="grid grid-cols-2 gap-4 sm:flex sm:flex-wrap">
        {STATUSES.map((s) => (
          <div
            key={s}
            className="pt-2.5 sm:flex-[1_1_170px]"
            style={{ borderTop: s === "not_in" ? "3px dashed #9AA6B4" : `3px solid ${STATUS_FILL[s]}` }}
          >
            <p
              className="fig m-0 text-[22px] font-semibold sm:text-[26px]"
              style={{ color: s === "differs" ? DIFF_TEXT : s === "not_in" ? MUTED : undefined }}
            >
              {count(counts[s])}
            </p>
            <p className="m-0 mt-0.5 text-[14px] font-semibold">{STATUS_TEXT[s].label}</p>
            <p className="m-0 mt-0.5 text-[13px] text-[#56637A]">{STATUS_TEXT[s].explain}</p>
          </div>
        ))}
      </div>
    </section>
  );
}

const CHILDREN_FIRST = 8;

function ChildAreas({ area, link, base }: { area: AreaPage; link: string; base: string }) {
  const [sort, setSort] = useState<ChildSort>("differences");
  const [all, setAll] = useState(false);
  if (area.children.length === 0) return null;
  const sorted = sortChildren(area.children, sort);
  const shown = all || sorted.length <= CHILDREN_FIRST + 2 ? sorted : sorted.slice(0, CHILDREN_FIRST);
  const [one, many] = area.child_noun;
  const noun = one.charAt(0).toUpperCase() + one.slice(1);
  return (
    <section aria-labelledby="kids" className="flex flex-col gap-[18px]">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <H2 id="kids">{area.child_title}</H2>
        <div role="group" aria-label="Sort" className="flex gap-1 rounded-[12px] bg-[#F0F3F8] p-1 text-[14px]">
          {(
            [
              ["differences", "Most differences"],
              ["name", "A–Z"],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              aria-pressed={sort === key}
              onClick={() => setSort(key)}
              className={`min-h-11 rounded-[9px] border-none px-3.5 ${sort === key ? "bg-[#0B1426] font-semibold text-white" : "bg-transparent text-[#0B1426]"}`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      <div className="overflow-x-auto">
        <table className="lt text-[15px] sm:min-w-[760px]">
          <thead>
            <tr>
              <th scope="col" className="w-[44%] sm:w-[26%]">{noun}</th>
              <th scope="col" className="w-[36%] sm:w-[40%]">Units by status</th>
              <th scope="col" className="w-[20%] !text-right sm:w-[12%]">Differs</th>
              <th scope="col" className="hidden w-[22%] !text-right sm:table-cell">INEC · agents in</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((c) => (
              <tr key={c.rest}>
                <th scope="row">
                  <a href={livePageHref(base, link, c.rest)} data-live className="inline-block min-h-6 font-bold !text-[#0B1426] underline-offset-2 hover:underline">
                    {c.name}
                  </a>
                  <span className="block text-[13px] font-normal text-[#56637A]">
                    {count(c.units)} {c.units === 1 ? "unit" : "units"}
                    {c.partial ? " · part only" : ""}
                  </span>
                  <span className="mt-0.5 block text-[13px] font-normal sm:hidden">
                    <span className="block" style={{ color: INEC_TEXT }}>
                      INEC in <span className="fig">{count(c.inec_in)}</span>
                    </span>
                    <span className="block" style={{ color: AGENT_TEXT }}>
                      Agents in <span className="fig">{count(c.agents_in)}</span>
                    </span>
                  </span>
                </th>
                <td>
                  <div
                    className="flex h-2.5 gap-0.5 overflow-hidden rounded-[5px]"
                    role="img"
                    aria-label={statusSummary(c.counts, c.units)}
                  >
                    {STATUSES.filter((s) => c.counts[s] > 0).map((s) => (
                      <div key={s} style={{ flex: c.counts[s], background: STATUS_FILL[s] || "#E6EAF1" }} />
                    ))}
                  </div>
                </td>
                <td className="fig !text-right font-bold" style={{ color: c.counts.differs ? DIFF_TEXT : MUTED }}>
                  {count(c.counts.differs)}
                </td>
                <td className="fig hidden !text-right sm:table-cell" style={{ color: INEC_TEXT }}>
                  {count(c.inec_in)} · <span style={{ color: AGENT_TEXT }}>{count(c.agents_in)}</span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {shown.length < sorted.length && (
        <button
          type="button"
          onClick={() => setAll(true)}
          className="inline-flex min-h-12 items-center gap-2 self-start rounded-[10px] bg-[#0B1426] px-5 text-[15px] font-semibold text-white"
        >
          All {count(sorted.length)} {many}
          <ArrowIcon />
        </button>
      )}
    </section>
  );
}

function ArrowIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true">
      <path d="M5 12h14M13 6l6 6-6 6" />
    </svg>
  );
}

// --- Ward page (phone first) ------------------------------------------------

const UNITS_FIRST = 20;

const CARD: Record<LiveStatus, { bg: string; edge: string | null; text: string }> = {
  differs: { bg: "#FFF7EC", edge: DIFF_BAR, text: DIFF_TEXT },
  match: { bg: "#F6F8FB", edge: INK, text: INK },
  waiting: { bg: "#F2F4FF", edge: AGENT_BAND_BAR, text: AGENT_TEXT },
  inec_only: { bg: "#F6F8FB", edge: INEC_BAR, text: MUTED },
  not_in: { bg: "#FFFFFF", edge: null, text: MUTED },
};

export function WardView({ data, ward, base }: { data: LiveEnvelope; ward: WardPage; base: string }) {
  const link = data.election.link;
  const [filter, setFilter] = useState<UnitFilter>("all");
  const [all, setAll] = useState(false);
  const units = filterUnits(ward.polling_units, filter);
  const shown = all || units.length <= UNITS_FIRST + 5 ? units : units.slice(0, UNITS_FIRST);
  const n = (s: LiveStatus) => ward.polling_units.filter((u) => u.status === s).length;
  const v = ward.versus;
  return (
    <>
      <Band base={base} builtAt={data.built_at}>
        <div className="mx-auto flex max-w-[720px] flex-col pb-5 pt-4">
          <Tabs data={data} base={base} />
          <div className="mt-[18px]">
            <Crumbs crumbs={ward.crumbs.slice(0, -1)} link={link} base={base} here="Ward" />
          </div>
          <h1 className="m-0 mt-1.5 text-[36px] font-black leading-none tracking-[-0.03em] text-white sm:text-[48px]">{ward.name}</h1>
          <p className="m-0 mt-1.5 text-[14px] text-[#9FB0CC]">
            <span className="fig">{count(ward.units)}</span> polling {ward.units === 1 ? "unit" : "units"}
            <span className="sr-only"> · {electionLine(data)}</span>
          </p>
          <div className="mt-4">
            <Coverage inecIn={ward.inec_in} agentsIn={ward.agents_in} units={ward.units} big={false} />
          </div>
        </div>
      </Band>
      <div className="mx-auto max-w-[720px] sm:px-4 sm:pt-4">
        <LightNotice />
      </div>
      <main id="main-content" className="mx-auto flex max-w-[720px] flex-col gap-7 px-4 pb-10 pt-[22px]">
        <section aria-labelledby="wt" className="flex flex-col gap-2.5">
          <div className="flex flex-col gap-[3px]">
            <h2 id="wt" className="m-0 text-[22px] font-extrabold tracking-[-0.02em]">Ward totals</h2>
            <p className="m-0 text-[13px] text-[#56637A]">
              {v.units === 0 ? "No unit has a figure from both yet" : `Over the ${count(v.units)} ${v.units === 1 ? "unit" : "units"} where both have a figure`}
            </p>
          </div>
          <table className="lt tight text-[15px]">
            <thead>
              <tr>
                <th scope="col" className="w-[36%]">Party</th>
                <th scope="col" className="w-[32%] !text-right">INEC</th>
                <th scope="col" className="w-[32%] !text-right" style={{ color: AGENT_TEXT }}>Party agents</th>
              </tr>
            </thead>
            <tbody>
              {v.parties.map((p) => (
                <tr key={p.code}>
                  <th scope="row" className={p.code === "OTHERS" ? "font-semibold text-[#3B475C]" : "font-extrabold"}>
                    {p.label}
                  </th>
                  <td className="fig !text-right" style={{ color: INEC_TEXT }}>{count(p.inec)}</td>
                  <td className="!text-right">
                    <span className="fig font-semibold" style={{ color: AGENT_TEXT }}>{count(p.agent)}</span>
                    {p.difference !== 0 && (
                      <span className="fig block text-[12px]" style={{ color: DIFF_TEXT }}>
                        {signed(p.difference)}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
            <tfoot>
              <tr>
                <th scope="row">Total valid</th>
                <td className="fig !text-right font-semibold">{count(v.total.inec)}</td>
                <td className="!text-right">
                  <span className="fig font-bold" style={{ color: AGENT_TEXT }}>{count(v.total.agent)}</span>
                  {v.total.difference !== 0 && (
                    <span className="fig block text-[12px]" style={{ color: DIFF_TEXT }}>
                      {signed(v.total.difference)}
                    </span>
                  )}
                </td>
              </tr>
            </tfoot>
          </table>
        </section>
        <section aria-labelledby="pus" className="flex flex-col gap-3">
          <h2 id="pus" className="m-0 text-[22px] font-extrabold tracking-[-0.02em]">Polling units</h2>
          <div role="group" aria-label="Show" className="flex gap-1 rounded-[11px] bg-[#F0F3F8] p-1 text-[13px] sm:text-[14px]">
            {(
              [
                ["all", "All", ward.polling_units.length],
                ["differs", "Differs", n("differs")],
                ["waiting", "Waiting", n("waiting")],
              ] as const
            ).map(([key, label, k]) => (
              <button
                key={key}
                type="button"
                aria-pressed={filter === key}
                onClick={() => {
                  setFilter(key);
                  setAll(false);
                }}
                className={`min-h-11 flex-1 rounded-[8px] border-none ${filter === key ? "bg-[#0B1426] font-semibold text-white" : "bg-transparent text-[#0B1426]"}`}
              >
                {label} <span className="fig">{k}</span>
              </button>
            ))}
          </div>
          {units.length === 0 ? (
            <p className="m-0 text-[14px] text-[#56637A]">No polling unit here is {filter === "differs" ? "different" : "waiting for INEC"} right now.</p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {shown.map((u) => (
                <li key={u.code}>
                  <UnitCard unit={u} href={livePageHref(base, link, `pu/${u.code}`)} />
                </li>
              ))}
            </ul>
          )}
          {shown.length < units.length && (
            <button
              type="button"
              onClick={() => setAll(true)}
              className="flex min-h-12 items-center justify-center rounded-[10px] bg-[#0B1426] text-[15px] font-semibold text-white"
            >
              All {count(units.length)} polling units
            </button>
          )}
        </section>
      </main>
      <Footer />
    </>
  );
}

function UnitCard({ unit, href }: { unit: WardUnit; href: string }) {
  const look = CARD[unit.status];
  const figures = unitCardFigures(unit);
  return (
    <a
      href={href}
      data-live
      className="flex min-h-11 items-stretch gap-3 rounded-[12px] py-3 pl-0 pr-3.5 !text-[#0B1426] no-underline"
      style={{
        background: look.bg,
        boxShadow: look.edge ? `inset 4px 0 0 ${look.edge}` : undefined,
        border: look.edge ? undefined : "1.5px dashed #C5CDD7",
      }}
    >
      <span className="flex flex-1 flex-col gap-1 pl-4">
        <span className="flex justify-between gap-2">
          <span className="text-[15px] font-bold">{unit.name}</span>
          <span className="whitespace-nowrap text-[12px] font-bold" style={{ color: look.text }}>
            {STATUS_TEXT[unit.status].label}
          </span>
        </span>
        <span className="fig text-[12px] text-[#56637A]">
          {unit.code}
          {figures && (
            <>
              {" · "}
              {figures.lead}
              {figures.inec !== null && (
                <>
                  {" "}
                  <span style={{ color: INEC_TEXT }}>{figures.inec}</span>
                </>
              )}
              {figures.inec !== null && figures.agent !== null && " ·"}
              {figures.agent !== null && (
                <>
                  {" "}
                  <span style={{ color: AGENT_TEXT }}>{figures.agent}</span>
                </>
              )}
            </>
          )}
        </span>
      </span>
    </a>
  );
}

// --- Polling unit page ------------------------------------------------------

export function UnitView({ data, unit, base }: { data: LiveEnvelope; unit: UnitPage; base: string }) {
  const link = data.election.link;
  const differs = unit.differs_on;
  const checked = watClock(unit.agent_checked_at);
  const read = watClock(unit.inec_read_at);
  const total = unit.lines.find((l) => l.kind === "total");
  return (
    <>
      <Band base={base} builtAt={data.built_at}>
        <div className="mx-auto flex max-w-[720px] flex-col pb-[22px]">
          <div className="mt-[18px]">
            <Crumbs crumbs={unit.crumbs} link={link} base={base} here="Unit" />
          </div>
          <h1 className="m-0 mt-1.5 text-[34px] font-black leading-[1.02] tracking-[-0.03em] text-white sm:text-[44px]">{unit.name}</h1>
          <p className="m-0 mt-1.5 text-[14px] text-[#9FB0CC]">
            {data.election.label} · <span className="fig text-[#E8EEF8]">{unit.code}</span> · {STATUS_TEXT[unit.status].label}
          </p>
          <div className="mt-[18px] grid grid-cols-2 gap-2.5">
            <div className="rounded-[12px] bg-[#14213D] px-3.5 py-3">
              <p className="m-0 text-[12px] text-[#9FB0CC]">INEC · total valid</p>
              <p className="fig m-0 mt-1 text-[30px] font-semibold text-white">{count(total?.inec)}</p>
            </div>
            <div className="rounded-[12px] bg-[#1E2E63] px-3.5 py-3">
              <p className="m-0 text-[12px] text-[#A9BBFF]">Party agents · total valid</p>
              <p className="fig m-0 mt-1 text-[30px] font-semibold text-white">{count(total?.agent)}</p>
            </div>
          </div>
        </div>
      </Band>
      {differs.length > 0 && (
        <div className="bg-[#FFF0DB] shadow-[inset_0_3px_0_#F08C00]">
          <div className="mx-auto flex max-w-[720px] items-start gap-3 px-4 py-3.5" role="status">
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#9A4700" strokeWidth="2.2" aria-hidden="true" className="mt-px flex-none">
              <path d="M12 3l10 18H2z" />
              <path d="M12 10v5M12 18v.5" />
            </svg>
            <div>
              <p className="m-0 text-[17px] font-extrabold text-[#6E3300]">
                Differs on {differs.length} {differs.length === 1 ? "line" : "lines"}
              </p>
              <p className="m-0 mt-[3px] text-[14px] leading-[1.45] text-[#4D2A00]">{differsSentence(differs)}</p>
            </div>
          </div>
        </div>
      )}
      <main id="main-content" className="mx-auto flex max-w-[720px] flex-col gap-[22px] px-4 pb-10 pt-[22px]">
        <table className="lt tight text-[15px]">
          <thead>
            <tr>
              <th scope="col" className="w-[36%]">Line</th>
              <th scope="col" className="w-[21%] !text-right">INEC</th>
              <th scope="col" className="w-[24%] !text-right" style={{ color: AGENT_TEXT }}>Agents</th>
              <th scope="col" className="w-[19%] !text-right">Diff.</th>
            </tr>
          </thead>
          <tbody>
            {unit.lines
              .filter((l) => l.kind !== "total")
              .map((l) => {
                const bg = l.differs ? { background: "#FFF7EC" } : undefined;
                return (
                  <tr key={`${l.kind}:${l.key}`}>
                    <th scope="row" style={bg} className={l.kind === "party" && l.key !== "OTHERS" ? "font-extrabold" : "font-semibold text-[#3B475C]"}>
                      {l.label}
                    </th>
                    <td className="fig !text-right" style={{ ...bg, color: INEC_TEXT }}>{count(l.inec)}</td>
                    <td className="fig !text-right font-semibold" style={{ ...bg, color: AGENT_TEXT }}>{count(l.agent)}</td>
                    <td className="!text-right" style={bg}>
                      <LineDiff difference={l.difference} />
                    </td>
                  </tr>
                );
              })}
          </tbody>
          {total && (
            <tfoot>
              <tr>
                <th scope="row" className="font-bold">Total valid</th>
                <td className="fig !text-right font-semibold">{count(total.inec)}</td>
                <td className="fig !text-right font-bold" style={{ color: AGENT_TEXT }}>{count(total.agent)}</td>
                <td className="!text-right">
                  <LineDiff difference={total.difference} />
                </td>
              </tr>
            </tfoot>
          )}
        </table>
        <ol className="m-0 flex list-none flex-col p-0 text-[14px]">
          <li className="flex gap-3 pb-3.5">
            <span className="mt-[5px] size-2.5 flex-none rounded-full bg-[#3D5AFE]" aria-hidden="true" />
            <span className="flex flex-col gap-0.5">
              <span className="font-bold">Party agents&apos; sheet checked</span>
              <span className="fig text-[13px] text-[#56637A]">{checked ? `${checked} WAT` : "Not yet"}</span>
            </span>
          </li>
          <li className="flex gap-3">
            <span className="mt-[5px] size-2.5 flex-none rounded-full bg-[#B8C4D8]" aria-hidden="true" />
            <span className="flex flex-col gap-0.5">
              <span className="font-bold">INEC&apos;s IReV image read</span>
              <span className="fig text-[13px] text-[#56637A]">{read ? `${read} WAT` : "Not yet"}</span>
            </span>
          </li>
        </ol>
        {unit.irev_url && (
          <a
            href={unit.irev_url}
            target="_blank"
            rel="noopener noreferrer"
            className="box-border flex min-h-[52px] items-center justify-center gap-2 rounded-[12px] bg-[#0B1426] text-[15px] font-bold !text-white no-underline"
          >
            See this unit on INEC&apos;s IReV
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true">
              <path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" />
            </svg>
            <span className="sr-only">(opens INEC&apos;s site in a new tab)</span>
          </a>
        )}
        <div className="overflow-hidden rounded-[12px]">
          <LightNotice>INEC&apos;s figures are as read from its IReV image of this unit&apos;s sheet. Only INEC&apos;s declaration is final.</LightNotice>
        </div>
      </main>
      <Footer />
    </>
  );
}

function LineDiff({ difference }: { difference: number | null }) {
  if (difference === null) return <span className="text-[13px] text-[#56637A]">{"—"}</span>;
  if (difference === 0) return <span className="text-[13px] text-[#56637A]">Same</span>;
  return (
    <span className="fig font-bold" style={{ color: DIFF_TEXT }}>
      {signed(difference)}
    </span>
  );
}

// --- Not published yet, and other quiet pages -------------------------------

function DarkPage({ base, children }: { base: string; children: ReactNode }) {
  return (
    <div className="band flex min-h-screen flex-col bg-[#0B1426] text-[#E8EEF8]">
      <div className="mx-auto flex w-full max-w-[720px] flex-1 flex-col px-4 pb-8">
        <header className="flex items-center justify-between border-b border-[#22314F] py-3.5">
          <Logo base={base} small />
        </header>
        <main id="main-content" className="flex flex-1 flex-col gap-[22px] pt-12">
          {children}
        </main>
        <p role="note" className="m-0 mt-7 rounded-[12px] border border-[#22314F] px-3.5 py-3 text-[13px] leading-normal text-[#C9D4E8]">
          <strong className="text-white">Reported by party agents, not official results.</strong> Only INEC&apos;s declaration is final.
        </p>
      </div>
    </div>
  );
}

function ChecksAgain({ every = "every minute" }: { every?: string }) {
  return (
    <p className="m-0 flex items-center gap-2 text-[14px] text-[#9FB0CC]">
      <span className="pulse size-2 rounded-full bg-[#6E8BFF]" aria-hidden="true" />
      Checks again {every}. No need to refresh.
    </p>
  );
}

export function OffView({ index, base, problem }: { index: LiveIndex | null; base: string; problem?: "busy" | "offline" }) {
  const day = index?.days[0] ?? null;
  return (
    <DarkPage base={base}>
      {day && <p className="m-0 text-[14px] text-[#9FB0CC]">{dayDate(day.date)}</p>}
      <h1 className="m-0 text-[40px] font-black leading-[0.98] tracking-[-0.035em] text-white sm:text-[44px]">
        {problem === "busy"
          ? "Very busy right now."
          : problem === "offline"
            ? "Cannot reach the figures."
            : "Figures start here when publishing opens."}
      </h1>
      <p className="m-0 text-[16px] leading-[1.55] text-[#C9D4E8]">
        {problem === "busy"
          ? "Too many requests from your network. The page tries again in a minute."
          : problem === "offline"
            ? "Check your connection. The page tries again in a minute."
            : "Party agents' figures beside INEC's from IReV, polling unit by polling unit, as they come in."}
      </p>
      {day && day.elections.length > 0 && (
        <ul className="m-0 flex list-none flex-col gap-2 p-0 text-[15px]">
          {day.elections.map((e) => (
            <li key={e.link} className="flex min-h-[52px] items-center justify-between gap-3 rounded-[12px] bg-[#14213D] px-4">
              {e.published ? (
                <a href={livePageHref(base, e.link)} data-live className="flex min-h-11 items-center font-semibold !text-white">
                  {e.long_label}
                </a>
              ) : (
                <span className="font-semibold text-white">{e.long_label}</span>
              )}
              <span className="text-[13px] text-[#9FB0CC]">{e.published ? "Published" : "Not published yet"}</span>
            </li>
          ))}
        </ul>
      )}
      <ChecksAgain />
    </DarkPage>
  );
}

export function PreparingView({ base }: { base: string }) {
  return (
    <DarkPage base={base}>
      <h1 className="m-0 text-[40px] font-black leading-[0.98] tracking-[-0.035em] text-white">Figures are being prepared.</h1>
      <p className="m-0 text-[16px] leading-[1.55] text-[#C9D4E8]">This election has just been published. Its figures appear within a minute or two.</p>
      <ChecksAgain every="every 10 seconds" />
    </DarkPage>
  );
}

export function NotFoundView({ base }: { base: string }) {
  return (
    <DarkPage base={base}>
      <h1 className="m-0 text-[40px] font-black leading-[0.98] tracking-[-0.035em] text-white">Page not found.</h1>
      <p className="m-0 text-[16px] leading-[1.55] text-[#C9D4E8]">
        This address is not on the live site.{" "}
        <a href={`${base}/`} data-live className="!text-[#A9BBFF] underline">
          Go to the front page
        </a>
        .
      </p>
    </DarkPage>
  );
}
