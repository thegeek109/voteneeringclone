"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { Chip, LINK, PRIMARY, SECONDARY, SMALL, SourcesNote, TH } from "@/components/inec";
import { Mono, Panel } from "@/components/results";
import { ElectionPicker } from "@/components/election-picker";
import { Notice } from "@/components/ui";
import { cn } from "@/lib/cn";
import { comparisonHref, escalationTone, evidencePackUrl, type EscalationList } from "@/lib/inec/inec";
import { useRoomElection } from "@/lib/results/use-room-election";
import { usePolled } from "@/lib/results/use-summary";

const TD = "px-3 py-3 align-top border-t border-line";
const PU_CODE = /^\d{2,3}-\d{2}-\d{2}-\d{3}$/;

/** Evidence packs: one polling unit's photos, INEC's image, the comparison and the timeline, as a zip. */
export function EvidenceView() {
  const params = useSearchParams();
  const election = useRoomElection(params.get("election"));
  const electionId = election.sample ? null : (election.selected?.id ?? null);
  const list = usePolled<EscalationList>(
    election.ready ? `/inec/escalations?show=all${electionId ? `&election=${electionId}` : ""}` : null,
    undefined,
    30_000,
  );
  const [code, setCode] = useState("");
  const clean = code.trim();
  const valid = PU_CODE.test(clean);

  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex max-w-[760px] flex-col gap-1.5">
          <h1 className="m-0 text-[34px] font-extrabold leading-tight tracking-[-0.7px]">Evidence</h1>
          <p className="m-0 text-[15px] text-ink-muted">
            An evidence pack is a zip for one polling unit: our agent&apos;s original photo, our copy of INEC&apos;s IReV
            image, the line-by-line comparison and the timeline, with the SHA-256 of every file. Every download is recorded.
          </p>
        </div>
        <ElectionPicker selectedId={election.selected?.id ?? null} className="w-full basis-full" />
      </div>

      <Panel label="Any polling unit" className="flex flex-col gap-3 px-[18px] py-4">
        <h2 className="m-0 text-[17px] font-extrabold">Any polling unit</h2>
        <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => e.preventDefault()}>
          <div className="flex flex-col gap-1.5">
            <label htmlFor="pu-code" className="text-[13px] font-bold text-ink-muted">Polling unit code</label>
            <input
              id="pu-code"
              value={code}
              placeholder="31-12-02-006"
              onChange={(e) => setCode(e.target.value)}
              className="min-h-11 w-[220px] rounded-[10px] border-[1.5px] border-line bg-surface px-3 font-mono text-[15px] font-semibold text-ink"
            />
          </div>
          {valid && electionId ? (
            <>
              <a className={PRIMARY} href={evidencePackUrl(clean, electionId)}>Download evidence pack</a>
              <Link className={SECONDARY} href={comparisonHref(clean, electionId)}>Open comparison</Link>
            </>
          ) : (
            <button type="button" className={PRIMARY} disabled>Download evidence pack</button>
          )}
        </form>
        {clean && !valid ? <span className="text-[13px] text-ink-muted">Write the code as on INEC&apos;s list, e.g. 31-12-02-006.</span> : null}
      </Panel>

      {list.error ? <Notice tone="warning">Could not load escalated units: {list.error}</Notice> : null}
      {list.data ? (
        <Panel label="Escalated polling units" className="overflow-hidden">
          <h2 className="m-0 px-[18px] pb-3 pt-4 text-[17px] font-extrabold">Escalated polling units</h2>
          <div className="relative overflow-x-auto">
            <table className="w-full min-w-[720px] border-collapse text-sm">
              <thead>
                <tr className="bg-surface-sunken">
                  <th scope="col" className={cn(TH, "pl-4")}>Case</th>
                  <th scope="col" className={TH}>Polling unit</th>
                  <th scope="col" className={TH}>Status</th>
                  <th scope="col" className={cn(TH, "pr-4 text-right")}>Evidence</th>
                </tr>
              </thead>
              <tbody>
                {list.data.items.map((e) => (
                  <tr key={e.id}>
                    <td className={cn(TD, "pl-4 font-mono font-semibold")}>{e.case}</td>
                    <td className={TD}>
                      <div className="font-bold">{e.polling_unit.name}</div>
                      <div className="text-xs text-ink-muted">
                        <Mono className="whitespace-nowrap font-medium">{e.polling_unit.code}</Mono> · {e.polling_unit.lga_name}
                      </div>
                    </td>
                    <td className={TD}><Chip tone={escalationTone(e.status)}>{e.status_label}</Chip></td>
                    <td className={cn(TD, "pr-4 text-right")}>
                      <span className="inline-flex flex-wrap justify-end gap-1.5">
                        <Link className={SMALL} href={comparisonHref(e.polling_unit.code, e.election.id)}>Open comparison</Link>
                        <a className={SMALL} href={evidencePackUrl(e.polling_unit.code, e.election.id)}>Evidence pack</a>
                      </span>
                    </td>
                  </tr>
                ))}
                {list.data.items.length === 0 ? (
                  <tr>
                    <td colSpan={4} className={cn(TD, "px-4 py-5 text-ink-muted")}>
                      Nothing escalated yet. Any unit&apos;s pack can be downloaded above, or from the{" "}
                      <Link className={LINK} href="/room/inec">INEC comparison</Link>.
                    </td>
                  </tr>
                ) : null}
              </tbody>
            </table>
          </div>
        </Panel>
      ) : null}
      {list.data ? <SourcesNote notice={list.data.notice} /> : null}
    </>
  );
}
