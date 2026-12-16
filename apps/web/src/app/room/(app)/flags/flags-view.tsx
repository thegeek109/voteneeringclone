"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { AgentReportedNote, Mono, Panel } from "@/components/results";
import { ElectionPicker } from "@/components/election-picker";
import { Badge, Notice } from "@/components/ui";
import { cn } from "@/lib/cn";
import { formatCount } from "@/lib/format/number";
import {
  KIND_LABEL,
  kindTone,
  SHEET_NOT_VERIFIED_LABEL,
  parseQueueView,
  editHref,
  mayEditResults,
  puHref,
  QUEUE_VIEWS,
  queueHref,
  queuePath,
  statusBadge,
  waitingFor,
  type Queue,
} from "@/lib/review/review";
import { useRoomElection } from "@/lib/results/use-room-election";
import { usePolled } from "@/lib/results/use-summary";
import { useMe } from "../room-session";

const TH = "px-3 py-3 text-left text-xs font-bold uppercase tracking-[0.4px] text-ink-muted border-b border-line";
const TD = "px-3 py-2.5 border-t border-line-soft align-top";
const LINK = "font-bold text-brand underline-offset-2 hover:underline";
const CHIP = "inline-flex min-h-11 items-center gap-2 rounded-full px-3.5 text-sm font-semibold";

export function FlagsView() {
  const params = useSearchParams();
  const router = useRouter();
  const election = useRoomElection(params.get("election"));
  // The review queue is real data only: with sample elections the API picks its current one.
  const electionId = election.sample ? null : election.selected?.id ?? params.get("election");
  const view = parseQueueView(params.get("view"));
  const redFlags = params.get("red_flags") === "1";
  const newSinceCheck = params.get("new") === "1";
  const sheetNotVerified = params.get("sheet") === "1";
  const page = Math.max(1, Number(params.get("page")) || 1);
  // "Waiting for approval" links from the results open the queue for one LGA or ward.
  const lga = params.get("lga");
  const ward = params.get("ward");
  const me = useMe();
  const mayEdit = mayEditResults(me.role);
  const path = election.ready ? queuePath({ election: electionId, view, redFlags, newSinceCheck, sheetNotVerified, lga, ward, page }) : null;
  const queue = usePolled<Queue>(path, undefined, 30_000);
  const q = queue.data;

  // "Waiting" ages count up between refreshes.
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNowMs(Date.now()), 30_000);
    return () => clearInterval(t);
  }, []);

  const go = (f: Partial<{ view: typeof view; redFlags: boolean; newSinceCheck: boolean; sheetNotVerified: boolean; page: number }>) =>
    router.push(queueHref({ election: electionId, view, redFlags, newSinceCheck, sheetNotVerified, lga, ward, page: 1, ...f }));
  const pages = q ? Math.max(1, Math.ceil(q.total / q.page_size)) : 1;
  const oldest = q?.items[0] && page === 1 ? waitingFor(q.items[0].received_at, nowMs) : null;

  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex flex-col gap-1">
          <h1 className="m-0 text-[28px] font-extrabold leading-tight tracking-[-0.6px]">Review queue</h1>
          <p className="m-0 text-[15px] text-ink-secondary">Results that need a person, oldest first.</p>
        </div>
        <ElectionPicker selectedId={election.selected?.id ?? null} className="w-full basis-full" />
      </div>

      {q ? (
        <dl className="m-0 flex flex-wrap gap-x-10 gap-y-3">
          {[
            ["Flagged", q.counts.flagged],
            ["Awaiting check", q.counts.awaiting_check],
            ["Red flags", q.counts.red_flags],
            ["Checked", q.counts.checked],
            ["Rejected", q.counts.rejected],
            ["New findings since check", q.counts.new_since_check ?? 0],
            [SHEET_NOT_VERIFIED_LABEL, q.counts.sheet_not_verified ?? 0],
          ].map(([label, n]) => (
            <div key={label} className="flex flex-col">
              <dt className="text-[13px] font-bold text-ink-muted">{label}</dt>
              <dd className="m-0 font-mono text-[26px] font-semibold leading-tight">{formatCount(Number(n))}</dd>
            </div>
          ))}
          {oldest ? (
            <div className="flex flex-col">
              <dt className="text-[13px] font-bold text-ink-muted">Oldest shown waiting</dt>
              <dd className="m-0 font-mono text-[26px] font-semibold leading-tight">{oldest}</dd>
            </div>
          ) : null}
        </dl>
      ) : null}

      <div className="flex flex-wrap items-center gap-2">
        <div role="group" aria-label="Status" className="flex flex-wrap gap-2">
          {QUEUE_VIEWS.map((v) => (
            <button
              key={v.key}
              type="button"
              aria-pressed={!newSinceCheck && view === v.key}
              onClick={() => go({ view: v.key, newSinceCheck: false })}
              className={cn(CHIP, !newSinceCheck && view === v.key ? "border-2 border-ink bg-ink text-canvas" : "border-[1.5px] border-line bg-surface text-ink")}
            >
              {v.label}
            </button>
          ))}
        </div>
        <label className={cn(CHIP, "cursor-pointer border-[1.5px] border-line bg-surface text-ink")}>
          <input
            type="checkbox"
            checked={redFlags}
            onChange={(e) => go({ redFlags: e.target.checked })}
            className="size-5 accent-brand"
          />
          Red flags only
        </label>
        <label className={cn(CHIP, "cursor-pointer border-[1.5px] border-line bg-surface text-ink")}>
          <input
            type="checkbox"
            checked={newSinceCheck}
            onChange={(e) => go({ newSinceCheck: e.target.checked })}
            className="size-5 accent-brand"
          />
          New findings since check
        </label>
        <label className={cn(CHIP, "cursor-pointer border-[1.5px] border-line bg-surface text-ink")}>
          <input
            type="checkbox"
            checked={sheetNotVerified}
            onChange={(e) => go({ sheetNotVerified: e.target.checked })}
            className="size-5 accent-brand"
          />
          {SHEET_NOT_VERIFIED_LABEL}
        </label>
      </div>

      {lga || ward ? (
        <Notice tone="info">
          Showing one {ward ? "ward" : "LGA"} only.{" "}
          <Link className={LINK} href={queueHref({ election: electionId, view, redFlags, newSinceCheck, sheetNotVerified })}>
            Show every area
          </Link>
        </Notice>
      ) : null}
      <AgentReportedNote />
      {queue.error ? <Notice tone={q ? "warning" : "error"}>Could not load the queue: {queue.error}</Notice> : null}

      {!q ? (
        queue.error ? null : <p className="m-0 text-ink-muted">Loading the review queue…</p>
      ) : (
        <Panel label="Results to review" className="overflow-hidden">
          {q.items.length === 0 ? (
            <p className="m-0 px-5 py-5 text-[15px] text-ink-muted">
              {newSinceCheck
                ? "No reviewed result has new findings."
                : sheetNotVerified
                  ? "No result here has a sheet that could not be verified."
                  : `Nothing here${redFlags ? " with a red flag" : ""}. New results appear as agents send them.`}
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[880px] border-collapse text-sm">
                <thead className="bg-surface-sunken">
                  <tr>
                    <th scope="col" className={TH}>Polling unit</th>
                    <th scope="col" className={TH}>Agent</th>
                    <th scope="col" className={TH}>Status</th>
                    <th scope="col" className={TH}>Red flags and checks</th>
                    <th scope="col" className={`${TH} text-right`}>Waiting</th>
                    {mayEdit ? <th scope="col" className={TH}><span className="sr-only">Edit</span></th> : null}
                  </tr>
                </thead>
                <tbody>
                  {q.items.map((i) => {
                    const b = statusBadge(i.status, i.status_label);
                    return (
                      <tr key={i.result_id}>
                        <th scope="row" className={`${TD} text-left font-medium`}>
                          <Link href={puHref(i.pu_code, q.election_id)} className={cn(LINK, "whitespace-nowrap font-mono text-[13px]")}>
                            {i.pu_code}
                          </Link>
                          <span className="block text-[13px] text-ink-muted">
                            {i.pu_name} · {i.lga}
                          </span>
                        </th>
                        <td className={TD}>
                          {i.agent}
                          <span className="block text-[13px] text-ink-muted">v{i.version_number}</span>
                        </td>
                        <td className={TD}>
                          <span className={cn("whitespace-nowrap rounded-full px-2.5 py-1 text-xs font-bold", b.className)}>{b.label}</span>
                          {i.new_findings_since_check?.length ? (
                            <span className="mt-1 block text-[13px] font-bold text-st-flag-fg">New findings since check</span>
                          ) : null}
                        </td>
                        <td className={TD}>
                          {i.flags.length === 0 && !i.sheet_notes?.length ? (
                            <span className="text-[13px] text-ink-muted">All checks pass</span>
                          ) : (
                            <ul className="m-0 flex list-none flex-col gap-1 p-0">
                              {i.flags.map((f) => (
                                <li key={f.code} className="flex flex-wrap items-start gap-2">
                                  <Badge tone={kindTone(f.kind)}>{KIND_LABEL[f.kind] ?? f.kind}</Badge>
                                  <span className="min-w-0 flex-1 text-[13px]">
                                    {f.message}
                                    {f.decision ? (
                                      <span className="text-ink-muted"> · {f.decision === "fine" ? "Looked at, fine" : "Escalated"}</span>
                                    ) : null}
                                  </span>
                                </li>
                              ))}
                              {(i.sheet_notes ?? []).map((n) => (
                                <li key={n.code} className="flex flex-wrap items-start gap-2">
                                  <Badge tone="none">{SHEET_NOT_VERIFIED_LABEL}</Badge>
                                  <span className="min-w-0 flex-1 text-[13px]">{n.message}</span>
                                </li>
                              ))}
                            </ul>
                          )}
                        </td>
                        <td className={`${TD} whitespace-nowrap text-right`}>
                          <Mono>{waitingFor(i.received_at, nowMs)}</Mono>
                        </td>
                        {mayEdit ? (
                          <td className={`${TD} text-right`}>
                            {i.status === "awaiting_check" || i.status === "flagged" ? (
                              <Link
                                href={editHref(i.result_id)}
                                aria-label={`Edit the figures for ${i.pu_code}`}
                                className="inline-flex min-h-11 items-center rounded-xl border-[1.5px] border-line px-4 text-sm font-bold text-ink"
                              >
                                Edit
                              </Link>
                            ) : null}
                          </td>
                        ) : null}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Panel>
      )}

      {q && pages > 1 ? (
        <nav aria-label="Pages" className="flex flex-wrap items-center gap-3 text-[15px]">
          {page > 1 ? <Link className={LINK} href={queueHref({ election: electionId, view, redFlags, newSinceCheck, sheetNotVerified, lga, ward, page: page - 1 })}>Previous</Link> : null}
          <span>
            Page <Mono>{page}</Mono> of <Mono>{pages}</Mono> · <Mono>{formatCount(q.total)}</Mono> results
          </span>
          {page < pages ? <Link className={LINK} href={queueHref({ election: electionId, view, redFlags, newSinceCheck, sheetNotVerified, lga, ward, page: page + 1 })}>Next</Link> : null}
        </nav>
      ) : null}
    </>
  );
}
