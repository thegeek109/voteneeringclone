"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useId, useState } from "react";
import { SELECT, ElectionPickerView, useElectionDays } from "@/components/election-picker";
import { Chip, FilterChips } from "@/components/inec";
import { DemoBanner, LoadState, Mono, Panel } from "@/components/results";
import { Notice } from "@/components/ui";
import { api } from "@/lib/api/client";
import { telHref } from "@/lib/calls/calls";
import { cn } from "@/lib/cn";
import {
  attentionOrder,
  collationHref,
  collationPath,
  comparisonTone,
  coverageLine,
  FORM,
  gap,
  matches,
  noLevelNote,
  NOUN,
  PAGE_TITLE,
  SHOW_OPTIONS,
  showCounts,
  statusTone,
  sumsLine,
  tiles,
  type CollationLevel,
  type CollationPage,
  type CollationRow,
  type Show,
} from "@/lib/collation/collation";
import { areaName } from "@/lib/format/area";
import { formatDateTimeLagos } from "@/lib/format/datetime";
import { formatCount } from "@/lib/format/number";
import { formatPhone } from "@/lib/format/phone";
import { usePolled } from "@/lib/results/use-summary";

const TH = "whitespace-nowrap px-2 py-2 md:px-3 text-left text-xs font-bold uppercase tracking-[0.4px] text-ink-muted";
const TD = "px-2 py-2 md:px-3 border-t border-line-soft";
const NUM = `${TD} text-right font-mono whitespace-nowrap`;
const LINK = "font-bold text-brand underline-offset-2 hover:underline";

/**
 * Ward results (EC8B) and Local government results (EC8C): for the election
 * picked (same Election day picker and tabs as the other pages), each ward or
 * LGA of a state with its coalition agent's sheet beside the sum of the
 * polling units' agent results beneath it, differences flagged. A flag never
 * changes a figure. Every figure is agent-reported.
 */
export function CollationResultsView({ level }: { level: CollationLevel }) {
  const params = useSearchParams();
  const router = useRouter();
  const picker = useElectionDays(params.get("election"));
  const tab = picker.tab;
  const state = params.get("state");
  const lga = params.get("lga");
  const noLevel = tab ? noLevelNote(level, tab.type, tab.type_label) : null;
  const page = usePolled<CollationPage>(tab && !noLevel ? collationPath(level, tab.id, state, lga) : null);
  const p = page.data && page.data.election_id === tab?.id && page.data.level === level ? page.data : null;
  const [show, setShow] = useState<Show>("all");
  const stateId = useId();
  const lgaId = useId();
  const [one, many] = NOUN[level];
  const go = (election: string, s?: string | null, l?: string | null) => router.push(collationHref(level, election, s, l));
  const rows = p ? attentionOrder(p.rows).filter((r) => matches(r, show)) : [];
  const stateName = p?.states.find((s) => s.code === p.state_code)?.name;

  return (
    <>
      <DemoBanner />
      <main id="main-content" className="flex flex-1 flex-col gap-5 px-4 pb-10 pt-6 md:px-8">
        {picker.days && picker.days.length === 0 ? <Notice tone="info">No elections are set up yet.</Notice> : null}
        <ElectionPickerView state={picker} onPick={(id) => go(id, state, lga)} />

        <header className="flex flex-col gap-1.5">
          <h1 className="m-0 font-display text-[30px] leading-tight tracking-[-0.6px] md:text-[38px]">
            {PAGE_TITLE[level]}
          </h1>
          <p className="m-0 text-[15px] text-ink-secondary">
            {tab ? `${tab.type_label}` : ""}
            {stateName ? ` · ${areaName(stateName)}` : ""} · {cap(one)} collation sheets ({FORM[level]}) sent by
            coalition agents, beside the sum of their polling units&apos; results. All agent-reported.
          </p>
        </header>

        {p ? (
          <div className="flex flex-wrap items-end gap-3">
            <div className="flex min-w-0 flex-[1_1_220px] flex-col gap-1.5 md:flex-none">
              <label htmlFor={stateId} className="text-[13px] font-bold text-ink-secondary">State</label>
              <select
                id={stateId}
                value={p.state_code ?? ""}
                onChange={(e) => tab && go(tab.id, e.target.value, null)}
                className={SELECT}
              >
                {p.states.map((s) => (
                  <option key={s.code} value={s.code}>{areaName(s.name)}</option>
                ))}
              </select>
            </div>
            {level === "ward" ? (
              <div className="flex min-w-0 flex-[1_1_220px] flex-col gap-1.5 md:flex-none">
                <label htmlFor={lgaId} className="text-[13px] font-bold text-ink-secondary">Local government</label>
                <select
                  id={lgaId}
                  value={p.lga_code ?? ""}
                  onChange={(e) => tab && go(tab.id, p.state_code, e.target.value || null)}
                  className={SELECT}
                >
                  <option value="">All local governments</option>
                  {p.lgas.map((l) => (
                    <option key={l.code} value={l.code}>{areaName(l.name)}</option>
                  ))}
                </select>
              </div>
            ) : null}
          </div>
        ) : null}

        {noLevel ? <Notice tone="info">{noLevel}</Notice> : null}
        {p && tab && ((state && p.state_code !== state) || (lga && level === "ward" && p.lga_code !== lga)) ? (
          // Election tabs keep the area; this one is not in the election chosen.
          <Notice tone="info">
            Not in this election: the {lga && level === "ward" && p.lga_code !== lga ? "local government" : "state"} you were looking at has no{" "}
            {tab.type_label} election. Showing {p.lga_code && level === "ward" ? "" : "all local governments in "}
            {areaName(stateName ?? "") || "the first state"}.
          </Notice>
        ) : null}
        {page.error && p ? <Notice tone="warning">Could not refresh the figures: {page.error}</Notice> : null}
        <LoadState loading={Boolean(tab) && !noLevel && !p} error={noLevel ? null : page.error}>
          {p ? (
            <>
              <ul aria-label="Summary" className="m-0 grid list-none grid-cols-2 gap-3 p-0 lg:grid-cols-4">
                {tiles(level, p.totals).map((t) => (
                  <li key={t.label} className="flex min-w-0 flex-col gap-1 rounded-2xl border border-line bg-surface px-4 py-3.5">
                    <span className="text-[13px] font-bold text-ink-secondary">{t.label}</span>
                    <Mono className={cn("text-[26px] leading-tight", t.tone === "flag" && "text-st-flag-fg")}>
                      {formatCount(t.value)}
                    </Mono>
                    <span className="text-[13px] text-ink-muted">{t.note}</span>
                  </li>
                ))}
              </ul>
              <p className="m-0 text-[14px] text-ink-secondary">{sumsLine(p.totals)}</p>

              <FilterChips label={`Which ${many} to show`} options={SHOW_OPTIONS} value={show} counts={showCounts(p.rows)} onPick={setShow} />

              {p.rows.length === 0 ? (
                <Notice tone="info">No {many} in your area vote in this election here.</Notice>
              ) : rows.length === 0 ? (
                <Notice tone="info">No {many} match this filter.</Notice>
              ) : (
                <ul aria-label={cap(many)} className="m-0 flex list-none flex-col gap-3 p-0">
                  {rows.map((r) => (
                    <li key={r.code}>
                      <AreaSheet row={r} level={level} />
                    </li>
                  ))}
                </ul>
              )}
            </>
          ) : null}
        </LoadState>

        <p className="m-0 border-t border-line pt-4 text-[13px] text-ink-muted">
          {p?.notice ??
            "Agent-reported figures from the collation sheets. Not official INEC results. The polling-unit sums are agent-reported too."}{" "}
          A difference is marked for a person to look at; it never changes a figure.
        </p>
      </main>
    </>
  );
}

function AreaSheet({ row, level }: { row: CollationRow; level: CollationLevel }) {
  const sent = row.status !== "not_reported";
  return (
    <Panel label={`${row.name} ${NOUN[level][0]}`} className="flex flex-col gap-3 px-4 py-4 md:px-5">
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div className="flex min-w-0 flex-col gap-0.5">
          <h2 className="m-0 text-[17px] font-extrabold">
            {areaName(row.name)} <Mono className="whitespace-nowrap text-[14px] text-ink-muted">{row.code}</Mono>
          </h2>
          {level === "ward" ? <span className="text-[13px] text-ink-muted">{areaName(row.lga_name)} LGA</span> : null}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Chip tone={statusTone(row.status)}>{row.status_label}</Chip>
          {sent ? <Chip tone={comparisonTone(row.comparison)}>{row.comparison_label}</Chip> : null}
        </div>
      </div>

      <dl className="m-0 grid grid-cols-1 gap-x-6 gap-y-1.5 text-[14px] sm:grid-cols-2 lg:grid-cols-3">
        <Meta label="Coalition agent">
          {row.agent_name ? (
            <span className="flex flex-wrap items-center gap-x-2">
              <span className="font-semibold">{row.agent_name}</span>
              {row.agent_phone ? (
                <a href={telHref(row.agent_phone)} className={cn(LINK, "inline-flex min-h-11 items-center whitespace-nowrap")}>
                  {formatPhone(row.agent_phone)}
                </a>
              ) : null}
            </span>
          ) : (
            <span className="text-ink-muted">No coalition agent for this day</span>
          )}
        </Meta>
        <Meta label="Sent">
          {sent ? (
            <span>
              {formatDateTimeLagos(row.received_at)}
              {row.version_number && row.version_number > 1 ? ` · version ${row.version_number}` : ""}
              {row.sent_by && row.sent_by !== row.agent_name ? ` · by ${row.sent_by}` : ""}
            </span>
          ) : (
            <span className="text-ink-muted">Not sent yet</span>
          )}
        </Meta>
        <Meta label="Photo of the sheet">{sent ? <PhotoLink row={row} /> : <span className="text-ink-muted">None yet</span>}</Meta>
      </dl>

      {row.findings.length > 0 ? (
        <ul aria-label="Checks" className="m-0 flex list-none flex-col gap-1 rounded-xl bg-st-flag-bg px-3.5 py-2.5 text-[14px] text-st-flag-fg">
          {row.findings.map((f, i) => (
            <li key={`${f.code}-${i}`}>
              <strong>{f.kind === "red_flag" ? "Red flag" : "Check"}:</strong> {f.message}
            </li>
          ))}
        </ul>
      ) : null}

      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-[14px]">
          <caption className="sr-only">
            {areaName(row.name)}: the coalition agent&apos;s sheet beside the sum of its polling units&apos; agent results
          </caption>
          <thead>
            <tr>
              <th scope="col" className={TH}>Line</th>
              <th scope="col" className={cn(TH, "text-right")}>
                <span className="md:hidden">Sheet</span>
                <span className="hidden md:inline">Sheet ({FORM[level]})</span>
              </th>
              <th scope="col" className={cn(TH, "text-right")}>
                <span className="md:hidden">PU sum</span>
                <span className="hidden md:inline">Polling units&apos; sum</span>
              </th>
              <th scope="col" className={cn(TH, "text-right")}>
                <span className="md:hidden">Diff.</span>
                <span className="hidden md:inline">Difference</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {row.lines.map((l) => (
              <tr key={l.key} className={cn(l.key === "valid" && "font-bold", l.differs && "bg-st-flag-bg")}>
                <th scope="row" className={cn(TD, "text-left font-semibold")}>
                  {l.key === "valid" || l.key === "OTHERS" ? (
                    <>
                      <span className="md:hidden">{l.key === "valid" ? "Valid votes" : "Others"}</span>
                      <span className="hidden md:inline">{l.label}</span>
                    </>
                  ) : (
                    <>
                      <span className="whitespace-nowrap">{l.key}</span>
                      <span className="hidden font-normal text-ink-secondary md:inline"> · {l.label}</span>
                    </>
                  )}
                </th>
                <td className={NUM}>{l.reported === null ? "—" : formatCount(l.reported)}</td>
                <td className={NUM}>{formatCount(l.pu_sum)}</td>
                <td className={cn(NUM, l.differs && "text-st-flag-fg")}>
                  {gap(l) === null ? "—" : gap(l)}
                  {l.differs ? <span className="block font-sans text-[12px] font-bold md:ml-1 md:inline">Differs</span> : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="m-0 text-[13px] text-ink-muted">{coverageLine(row)}.</p>
    </Panel>
  );
}

function Meta({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col">
      <dt className="text-[12px] font-bold uppercase tracking-[0.4px] text-ink-muted">{label}</dt>
      <dd className="m-0">{children}</dd>
    </div>
  );
}

/** "View photo": a short-lived, audited link, fetched on press. */
function PhotoLink({ row }: { row: CollationRow }) {
  const [problem, setProblem] = useState<string | null>(null);
  if (!row.photo_id) return <span className="text-ink-muted">No photo sent</span>;
  if (row.photo_state === "missing") return <Chip tone="danger">Photo file missing from storage</Chip>;
  const open = async () => {
    setProblem(null);
    try {
      const link = await api<{ url: string }>(`/collation-photos/${row.photo_id}/view`);
      window.open(link.url, "_blank", "noopener,noreferrer");
    } catch (e) {
      setProblem(e instanceof Error ? e.message : String(e));
    }
  };
  return (
    <span className="flex flex-col">
      <button type="button" onClick={() => void open()} className={cn(LINK, "min-h-11 self-start text-left")}>
        View photo
      </button>
      {problem ? <span className="text-[13px] text-alert-fg">{problem}</span> : null}
    </span>
  );
}

function cap(s: string): string {
  return s.charAt(0).toUpperCase() + s.slice(1);
}
