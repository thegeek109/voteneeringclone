"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { CallLink } from "@/components/agent-call";
import { ElectionPicker, SELECT } from "@/components/election-picker";
import { Mono, Panel } from "@/components/results";
import { Badge, Notice } from "@/components/ui";
import { VoiceCall } from "@/components/voice-call";
import { lastFour } from "@/lib/calls/voice";
import {
  OUTCOME_FILTERS,
  outcomeTone,
  parseOutcome,
  wrongUploadsHref,
  wrongUploadsPath,
  type OutcomeFilter,
  type WrongUploads,
} from "@/lib/calls/wrong-uploads";
import { cn } from "@/lib/cn";
import { formatCount } from "@/lib/format/number";
import { puHref } from "@/lib/review/review";
import { useRoomElection } from "@/lib/results/use-room-election";
import { usePolled } from "@/lib/results/use-summary";

const TH = "px-3 py-3 text-left text-xs font-bold uppercase tracking-[0.4px] text-ink-muted border-b border-line";
const TD = "px-3 py-2.5 border-t border-line-soft align-top";
const LINK = "font-bold text-brand underline-offset-2 hover:underline";
const CHIP = "inline-flex min-h-11 items-center gap-2 rounded-full px-3.5 text-sm font-semibold";

/**
 * Wrong uploads (spec 8.23): every "wrong sheet?" warning an agent's phone
 * showed before Send, newest first, in the reader's area. Call the agent from
 * here (the call is logged like every call).
 */
export function WrongUploadsView() {
  const params = useSearchParams();
  const router = useRouter();
  const election = useRoomElection(params.get("election"));
  const electionId = election.sample ? null : election.selected?.id ?? params.get("election");
  const lga = params.get("lga");
  const outcome = parseOutcome(params.get("outcome"));
  const page = Math.max(1, Number(params.get("page")) || 1);
  const path = election.ready ? wrongUploadsPath({ election: electionId, lga, outcome, page }) : null;
  const polled = usePolled<WrongUploads>(path, undefined, 30_000);
  const w = polled.data;
  const go = (f: Partial<{ lga: string | null; outcome: OutcomeFilter; page: number }>) =>
    router.push(wrongUploadsHref({ election: electionId, lga, outcome, page: 1, ...f }));
  const pages = w ? Math.max(1, Math.ceil(w.count / w.page_size)) : 1;

  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex flex-col gap-1">
          <h1 className="m-0 text-[28px] font-extrabold leading-tight tracking-[-0.6px]">Wrong uploads</h1>
          <p className="m-0 text-[15px] text-ink-secondary">
            Each time an agent&apos;s phone warned that the photo looked like the wrong sheet, newest first.
          </p>
        </div>
        <ElectionPicker selectedId={election.selected?.id ?? null} className="w-full basis-full" />
      </div>

      {w ? (
        <dl className="m-0 flex flex-wrap gap-x-10 gap-y-3">
          {[
            ["Warnings shown", w.counts.total],
            ["Sent anyway", w.counts.sent_anyway],
            ["Retook the photo", w.counts.retook],
            ["Left the screen", w.counts.left],
            ["No answer yet", w.counts.none],
          ].map(([label, n]) => (
            <div key={label} className="flex flex-col">
              <dt className="text-[13px] font-bold text-ink-muted">{label}</dt>
              <dd className="m-0 font-mono text-[26px] font-semibold leading-tight">{formatCount(Number(n))}</dd>
            </div>
          ))}
        </dl>
      ) : null}

      <div className="flex flex-wrap items-center gap-3">
        <div role="group" aria-label="Outcome" className="flex flex-wrap gap-2">
          {OUTCOME_FILTERS.map((f) => (
            <button
              key={f.key ?? "all"}
              type="button"
              aria-pressed={outcome === f.key}
              onClick={() => go({ outcome: f.key })}
              className={cn(CHIP, outcome === f.key ? "border-2 border-ink bg-ink text-canvas" : "border-[1.5px] border-line bg-surface text-ink")}
            >
              {f.label}
              {w ? <span className="font-mono text-[13px]">{formatCount(w.counts[f.count])}</span> : null}
            </button>
          ))}
        </div>
        <label className="flex items-center gap-2 text-sm font-bold">
          Local government
          <select className={SELECT} value={lga ?? ""} onChange={(e) => go({ lga: e.target.value || null })}>
            <option value="">All in your area</option>
            {(w?.lgas ?? []).map((l) => (
              <option key={l.id} value={l.id}>
                {l.name}
              </option>
            ))}
          </select>
        </label>
        <VoiceCall election={electionId} hint="Call by voice: say “call” and a name, or “call polling unit” and its code." />
      </div>

      <p className="m-0 text-[13px] text-ink-muted">
        What the sheet looked like comes from the system&apos;s reading of the photo, which can be wrong. Nothing here
        changes a result: one sent anyway arrives Flagged for review.
      </p>
      {polled.error ? <Notice tone={w ? "warning" : "error"}>Could not load wrong uploads: {polled.error}</Notice> : null}

      {!w ? (
        polled.error ? null : <p className="m-0 text-ink-muted">Loading wrong uploads…</p>
      ) : (
        <Panel label="Warnings shown to agents" className="overflow-hidden">
          {w.items.length === 0 ? (
            <p className="m-0 px-5 py-5 text-[15px] text-ink-muted">
              {outcome || lga ? "No warnings match these filters." : "No agent has been warned about a wrong sheet."}
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[1040px] border-collapse text-sm">
                <thead className="bg-surface-sunken">
                  <tr>
                    <th scope="col" className={TH}>Time</th>
                    <th scope="col" className={TH}>Agent</th>
                    <th scope="col" className={TH}>Polling unit</th>
                    <th scope="col" className={TH}>Sent as</th>
                    <th scope="col" className={TH}>Sheet looked like</th>
                    <th scope="col" className={TH}>Message shown</th>
                    <th scope="col" className={TH}>Outcome</th>
                  </tr>
                </thead>
                <tbody>
                  {w.items.map((i) => (
                    <tr key={i.id}>
                      <td className={`${TD} whitespace-nowrap`}>
                        <Mono>{i.received_at_text}</Mono>
                      </td>
                      <th scope="row" className={`${TD} text-left font-medium`}>
                        {i.agent.full_name}
                        <span className="mt-0.5 flex flex-wrap items-center gap-2 text-[13px] font-normal text-ink-muted">
                          <Mono>{lastFour(i.agent.phone)}</Mono>
                          <CallLink
                            agent={{
                              id: i.agent.id,
                              name: i.agent.full_name,
                              phone: i.agent.phone,
                              where: `${i.polling_unit.code} · ${i.polling_unit.name}`,
                            }}
                            onLogged={polled.reload}
                            className="min-h-11 px-3"
                          >
                            <span>
                              Call<span className="sr-only"> {i.agent.full_name}</span>
                            </span>
                          </CallLink>
                        </span>
                      </th>
                      <td className={TD}>
                        <Link href={puHref(i.polling_unit.code, w.election_id)} className={cn(LINK, "whitespace-nowrap font-mono text-[13px]")}>
                          {i.polling_unit.code}
                        </Link>
                        <span className="block text-[13px] text-ink-muted">
                          {i.polling_unit.name} · {i.polling_unit.ward_name} · {i.polling_unit.lga_name}
                        </span>
                      </td>
                      <td className={TD}>{i.sent_as ?? "—"}</td>
                      <td className={TD}>{i.looked_like}</td>
                      <td className={`${TD} max-w-[320px] text-[13px]`}>{i.message}</td>
                      <td className={TD}>
                        <Badge tone={outcomeTone(i.outcome)}>{i.outcome_label}</Badge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Panel>
      )}

      {w && pages > 1 ? (
        <nav aria-label="Pages" className="flex flex-wrap items-center gap-3 text-[15px]">
          {page > 1 ? <Link className={LINK} href={wrongUploadsHref({ election: electionId, lga, outcome, page: page - 1 })}>Previous</Link> : null}
          <span>
            Page <Mono>{page}</Mono> of <Mono>{pages}</Mono> · <Mono>{formatCount(w.count)}</Mono> warnings
          </span>
          {page < pages ? <Link className={LINK} href={wrongUploadsHref({ election: electionId, lga, outcome, page: page + 1 })}>Next</Link> : null}
        </nav>
      ) : null}
    </>
  );
}
