"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Chip, FilterChips, LINK, SECONDARY, SMALL, SourcesNote, TestDataNote, TH } from "@/components/inec";
import { Mono, Panel } from "@/components/results";
import { ElectionPicker } from "@/components/election-picker";
import { Notice } from "@/components/ui";
import { cn } from "@/lib/cn";
import { formatCount, formatShare } from "@/lib/format/number";
import {
  comparisonHref,
  FILTERS,
  isShow,
  LEGEND,
  listHref,
  pair,
  partyColumns,
  signed,
  statusTone,
  type ComparisonList,
  type Show,
  type Tone,
} from "@/lib/inec/inec";
import { useRoomElection } from "@/lib/results/use-room-election";
import { usePolled } from "@/lib/results/use-summary";
import { useMe } from "../room-session";
import { FetcherPanel } from "./fetcher-panel";

const TD = "px-3 py-3 align-top border-t border-line";

function legendTone(status: string): Tone {
  if (status === "explained") return "explained";
  if (status === "escalated") return "danger";
  return statusTone(status as Parameters<typeof statusTone>[0]);
}

/** All polling units: our agents' figures next to INEC's IReV images. */
export function InecListView() {
  const me = useMe();
  const params = useSearchParams();
  const router = useRouter();
  const election = useRoomElection(params.get("election"));
  const electionId = election.sample ? null : (election.selected?.id ?? params.get("election"));
  const showParam = params.get("show");
  const show: Show = isShow(showParam) ? showParam : "attention";
  const page = Math.max(1, Number(params.get("page")) || 1);
  const q = new URLSearchParams({ show, page: String(page), page_size: "100" });
  if (electionId) q.set("election", electionId);
  const list = usePolled<ComparisonList>(election.ready ? `/inec/comparisons?${q}` : null, undefined, 30_000);
  const data = list.data;

  const cols = data ? partyColumns(data.totals.parties, me.client_party) : [];
  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;
  const c = data?.coverage;

  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex max-w-[760px] flex-col gap-1.5">
          <h1 className="m-0 text-[34px] font-extrabold leading-tight tracking-[-0.7px]">INEC comparison</h1>
          <p className="m-0 text-[15px] leading-normal text-ink-muted">
            Our agents&apos; figures next to the EC8A images INEC published on IReV, read by the system. A difference is
            flagged for a person to check. Nothing here changes a figure.
          </p>
        </div>
        <div className="flex flex-wrap items-end gap-3">
          <ElectionPicker selectedId={election.selected?.id ?? null} className="w-full basis-full" />
          {data ? (
            <a className={SECONDARY} href={`/api/v1/inec/differences.csv?election=${data.election.id}`}>
              Download differences (CSV)
            </a>
          ) : null}
        </div>
      </div>

      {data ? <SourcesNote notice={data.notice} /> : null}
      {data?.test_data ? <TestDataNote text={data.test_data_notice} /> : null}
      {list.error ? <Notice tone={data ? "warning" : "error"}>Could not load the comparison: {list.error}</Notice> : null}
      {!data && !list.error ? <p className="m-0 text-ink-muted">Loading the comparison…</p> : null}

      {data && c ? (
        <>
          <Panel label="Coverage" className="flex flex-wrap">
            {[
              { k: "Compared", v: c.compared, sub: `units with both results, of ${formatCount(c.polling_units)}` },
              { k: "Match", v: c.match, sub: `${formatShare(c.match, c.compared)} of compared` },
              { k: "Needs a person", v: c.needs_a_person, sub: `${formatCount(c.leader_changes)} where the leader changes` },
              { k: "Not on IReV yet", v: c.not_on_irev, sub: "our agent has sent" },
              { k: "No agent result", v: c.no_agent_result, sub: "INEC has published" },
            ].map((s, i) => (
              <div key={s.k} className={cn("flex min-w-[170px] flex-1 flex-col gap-1 px-[18px] py-4", i > 0 && "border-l border-line")}>
                <span className="text-[13px] font-bold text-ink-muted">{s.k}</span>
                <Mono className="text-[26px] text-ink">{formatCount(s.v)}</Mono>
                <span className="text-xs text-ink-muted">{s.sub}</span>
              </div>
            ))}
          </Panel>

          <div className="flex flex-wrap items-start gap-[22px]">
            <Panel label="Polling units" className="min-w-0 flex-[2.2_1_760px] overflow-hidden">
              <div className="flex flex-col gap-3 border-b border-line px-[18px] pb-3.5 pt-4">
                <h2 className="m-0 text-[17px] font-extrabold">Polling units</h2>
                <FilterChips
                  label="Show"
                  options={FILTERS}
                  value={show}
                  counts={data.counts}
                  onPick={(id) => router.push(listHref(id, electionId))}
                />
              </div>
              <div className="relative overflow-x-auto">
                <table className="w-full min-w-[780px] border-collapse text-sm">
                  <thead>
                    <tr className="bg-surface-sunken">
                      <th scope="col" className={cn(TH, "pl-4")}>Polling unit</th>
                      <th scope="col" className={TH}>Status</th>
                      <th scope="col" className={TH}>Biggest difference</th>
                      {cols.map((p) => (
                        <th key={p} scope="col" className={cn(TH, "text-right", p === me.client_party && "text-brand")}>
                          {p}
                          <br />
                          <span className="font-semibold">agent · IReV</span>
                        </th>
                      ))}
                      <th scope="col" className={TH}>
                        <span className="sr-only">Open</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.items.map((r) => (
                      <tr key={r.polling_unit.code}>
                        <td className={cn(TD, "pl-4")}>
                          <div className="font-bold">{r.polling_unit.name}</div>
                          <div className="text-xs text-ink-muted">
                            <Mono className="whitespace-nowrap font-medium">{r.polling_unit.code}</Mono> · {r.polling_unit.lga_name} ·{" "}
                            {r.polling_unit.ward_name}
                          </div>
                        </td>
                        <td className={TD}>
                          <div className="flex flex-col items-start gap-1">
                            <Chip tone={statusTone(r.status)}>{r.status_label}</Chip>
                            {r.explained ? <Chip tone="explained">Explained</Chip> : null}
                            {r.escalation ? (
                              <Chip tone="danger">
                                Escalated · <span className="font-mono">{r.escalation.case}</span>
                              </Chip>
                            ) : null}
                          </div>
                        </td>
                        <td className={cn(TD, "max-w-[340px] text-[13px] leading-snug")}>{r.summary}</td>
                        {cols.map((p) => (
                          <td key={p} className={cn(TD, "whitespace-nowrap text-right font-mono")}>
                            {pair(r.parties[p]?.agent, r.parties[p]?.irev)}
                          </td>
                        ))}
                        <td className={cn(TD, "text-right")}>
                          <Link className={SMALL} href={comparisonHref(r.polling_unit.code, data.election.id)}>
                            Compare<span className="sr-only"> {r.polling_unit.code}</span>
                          </Link>
                        </td>
                      </tr>
                    ))}
                    {data.items.length === 0 ? (
                      <tr>
                        <td colSpan={4 + cols.length} className={cn(TD, "px-4 py-5 text-ink-muted")}>
                          No polling units in this group.
                        </td>
                      </tr>
                    ) : null}
                  </tbody>
                </table>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-[18px] py-3 text-[13px] text-ink-muted">
                <span>
                  Showing <Mono>{formatCount(data.items.length)}</Mono> of <Mono>{formatCount(data.total)}</Mono>. Leader
                  changes first, then the biggest difference.
                </span>
                {pages > 1 ? (
                  <span className="flex items-center gap-2">
                    <button type="button" className={SMALL} disabled={page <= 1} onClick={() => router.push(listHref(show, electionId, page - 1))}>
                      Previous
                    </button>
                    <span>
                      Page <Mono>{page}</Mono> of <Mono>{pages}</Mono>
                    </span>
                    <button type="button" className={SMALL} disabled={page >= pages} onClick={() => router.push(listHref(show, electionId, page + 1))}>
                      Next
                    </button>
                  </span>
                ) : (
                  <span>Agent · IReV in each pair</span>
                )}
              </div>
            </Panel>

            <aside className="flex min-w-0 flex-[1_1_360px] flex-col gap-[22px]">
              <FetcherPanel electionId={data.election.id} isAdmin={me.role === "admin" || me.role === "super_admin"} />
              <Panel label="Party totals, both sources" className="overflow-hidden">
                <div className="flex flex-col gap-1 px-[18px] pb-2.5 pt-4">
                  <h2 className="m-0 text-[17px] font-extrabold">Party totals, both sources</h2>
                  <p className="m-0 text-[13px] text-ink-muted">
                    Only the <Mono>{formatCount(data.totals.units)}</Mono> polling unit{data.totals.units === 1 ? "" : "s"}{" "}
                    where both were read in full. Each unit counted once.
                  </p>
                </div>
                <table className="w-full border-collapse text-sm">
                  <thead>
                    <tr className="bg-surface-sunken">
                      <th scope="col" className={cn(TH, "pl-[18px]")}>Party</th>
                      <th scope="col" className={cn(TH, "text-right")}>Agents</th>
                      <th scope="col" className={cn(TH, "text-right")}>IReV</th>
                      <th scope="col" className={cn(TH, "pr-[18px] text-right")}>IReV − agent</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.totals.parties.map((p) => {
                      const d = p.irev - p.agent;
                      return (
                        <tr key={p.code} className="border-t border-line">
                          <th scope="row" className="py-2.5 pl-[18px] pr-2 text-left font-bold">{p.label}</th>
                          <td className="px-2 py-2.5 text-right font-mono">{formatCount(p.agent)}</td>
                          <td className="px-2 py-2.5 text-right font-mono">{formatCount(p.irev)}</td>
                          <td className={cn("py-2.5 pl-2 pr-[18px] text-right font-mono font-semibold", d === 0 ? "text-ink-muted" : d > 0 ? "text-st-wait-fg" : "text-st-flag-fg")}>
                            {signed(d)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </Panel>

              <Panel label="What each flag means" className="flex flex-col gap-2.5 px-[18px] py-4">
                <h2 className="m-0 text-[17px] font-extrabold">What each flag means</h2>
                {LEGEND.map((l) => (
                  <div key={l.status} className="flex items-start gap-2.5 text-[13px] leading-snug">
                    <Chip tone={legendTone(l.status)} className="flex-none">{l.label}</Chip>
                    <span className="text-ink-muted">{l.text}</span>
                  </div>
                ))}
              </Panel>
            </aside>
          </div>
          <p className="m-0 text-xs text-ink-muted">
            Open a unit to compare both images line by line. <Link className={LINK} href="/room/evidence">Evidence packs</Link>{" "}
            hold both images, the comparison and the timeline.
          </p>
        </>
      ) : null}
    </>
  );
}
