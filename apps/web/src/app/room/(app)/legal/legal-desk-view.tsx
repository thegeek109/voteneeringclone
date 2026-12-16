"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { Chip, FilterChips, NoteDialog, PRIMARY, SMALL, SourcesNote, TH } from "@/components/inec";
import { Mono, Panel } from "@/components/results";
import { ElectionPicker } from "@/components/election-picker";
import { Notice } from "@/components/ui";
import { api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { formatPhone } from "@/lib/format/phone";
import {
  comparisonHref,
  ESC_FILTERS,
  escalationTone,
  evidencePackUrl,
  isEscShow,
  nextMoves,
  statusTone,
  urgencyTone,
  type Escalation,
  type EscalationList,
  type EscalationStatus,
  type EscShow,
} from "@/lib/inec/inec";
import { useRoomElection } from "@/lib/results/use-room-election";
import { usePolled } from "@/lib/results/use-summary";
import { useMe } from "../room-session";

const TD = "px-3 py-3 align-top border-t border-line";
const timeFormat = new Intl.DateTimeFormat("en-GB", { timeZone: "Africa/Lagos", hour: "2-digit", minute: "2-digit", hour12: false });

/** Polling units escalated to the legal team, "act now" first. */
export function LegalDeskView() {
  const me = useMe();
  const params = useSearchParams();
  const router = useRouter();
  const election = useRoomElection(params.get("election"));
  const electionId = election.sample ? null : (election.selected?.id ?? params.get("election"));
  const showParam = params.get("show");
  const show: EscShow = isEscShow(showParam) ? showParam : "open";
  const q = new URLSearchParams({ show });
  if (electionId) q.set("election", electionId);
  const [tick, setTick] = useState(0);
  const list = usePolled<EscalationList>(election.ready ? `/inec/escalations?${q}&t=${tick}` : null, undefined, 20_000);
  const data = list.data;

  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<{ esc: Escalation; to: EscalationStatus; title: string } | null>(null);

  async function move(esc: Escalation, to: EscalationStatus, text?: string) {
    setBusy(esc.id);
    setError(null);
    try {
      await api(`/inec/escalations/${esc.id}/status`, { method: "POST", json: { status: to, note: text ?? null } });
      setNote(null);
      setTick((t) => t + 1);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  }

  const canChange = me.role === "legal" || me.role === "admin" || me.role === "super_admin";
  const go = (id: EscShow) => {
    const p = new URLSearchParams();
    if (id !== "open") p.set("show", id);
    if (electionId) p.set("election", electionId);
    router.push(`/room/legal${p.toString() ? `?${p}` : ""}`);
  };

  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-col gap-1.5">
          <h1 className="m-0 text-[34px] font-extrabold leading-tight tracking-[-0.7px]">{me.role === "legal" ? "Legal desk" : "Escalations"}</h1>
          <p className="m-0 text-[15px] text-ink-muted">
            Polling units the room has escalated to the legal team, with their evidence. &quot;Act now&quot; cases are first.
          </p>
        </div>
        <ElectionPicker selectedId={election.selected?.id ?? null} className="w-full basis-full" />
      </div>

      {data ? (
        <FilterChips label="Show" options={ESC_FILTERS} value={show} counts={data.counts} onPick={go} />
      ) : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
      {list.error ? <Notice tone={data ? "warning" : "error"}>Could not load escalations: {list.error}</Notice> : null}
      {!data && !list.error ? <p className="m-0 text-ink-muted">Loading escalations…</p> : null}

      {data ? (
        <Panel label="Escalations" className="overflow-hidden">
          <div className="relative overflow-x-auto">
            <table className="w-full min-w-[980px] border-collapse text-sm">
              <thead>
                <tr className="bg-surface-sunken">
                  <th scope="col" className={cn(TH, "pl-4")}>Case</th>
                  <th scope="col" className={TH}>Polling unit</th>
                  <th scope="col" className={TH}>What differs</th>
                  <th scope="col" className={TH}>Escalated</th>
                  <th scope="col" className={TH}>Status</th>
                  <th scope="col" className={cn(TH, "pr-4 text-right")}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((e) => {
                  const status = e.current_status ?? e.comparison_status;
                  return (
                    <tr key={e.id}>
                      <td className={cn(TD, "pl-4")}>
                        <div className="font-mono font-semibold">{e.case}</div>
                        <Chip tone={urgencyTone(e.urgency)} className="mt-1">{e.urgency_label}</Chip>
                      </td>
                      <td className={TD}>
                        <div className="font-bold">{e.polling_unit.name}</div>
                        <div className="text-xs text-ink-muted">
                          <Mono className="whitespace-nowrap font-medium">{e.polling_unit.code}</Mono> · {e.polling_unit.lga_name}
                        </div>
                        {e.agent_name ? (
                          <div className="mt-1 text-xs">
                            Agent: {e.agent_name}
                            {e.agent_phone ? (
                              <>
                                {" "}
                                <a className="whitespace-nowrap font-bold text-brand underline-offset-2 hover:underline" href={`tel:${e.agent_phone}`}>
                                  <Mono className="font-medium">{formatPhone(e.agent_phone)}</Mono>
                                </a>
                              </>
                            ) : null}
                          </div>
                        ) : null}
                      </td>
                      <td className={cn(TD, "max-w-[300px] text-[13px] leading-snug")}>
                        {status ? <Chip tone={statusTone(status, e.explained)}>{e.explained ? "Explained" : (e.current_status_label ?? e.comparison_status_label)}</Chip> : null}
                        <div className="mt-1">{e.current_summary ?? e.comparison_summary}</div>
                        {e.current_status && e.comparison_status && e.current_status !== e.comparison_status ? (
                          <div className="mt-1 text-xs text-ink-muted">When escalated: {e.comparison_status_label}</div>
                        ) : null}
                      </td>
                      <td className={cn(TD, "text-[13px] leading-snug")}>
                        <div>
                          <Mono className="font-medium">{timeFormat.format(new Date(e.at))}</Mono> by {e.by}
                        </div>
                        <div className="text-ink-muted">&ldquo;{e.reason}&rdquo;</div>
                      </td>
                      <td className={TD}>
                        <Chip tone={escalationTone(e.status)}>{e.status_label}</Chip>
                        {e.handled_by && e.status !== "new" ? <div className="mt-1 text-xs text-ink-muted">{e.status === "closed" ? "Last handled" : "By"} {e.handled_by}</div> : null}
                        {e.closing_note ? <div className="mt-1 max-w-[200px] text-xs text-ink-muted">&ldquo;{e.closing_note}&rdquo;</div> : null}
                      </td>
                      <td className={cn(TD, "pr-4 text-right")}>
                        <div className="inline-flex flex-wrap justify-end gap-1.5">
                          <Link className={SMALL} href={comparisonHref(e.polling_unit.code, e.election.id)}>Open comparison</Link>
                          <a className={SMALL} href={evidencePackUrl(e.polling_unit.code, e.election.id)}>Evidence pack</a>
                          {canChange
                            ? nextMoves(e.status).map((m) => (
                                <button
                                  key={m.to}
                                  type="button"
                                  disabled={busy === e.id}
                                  className={m.to === "handling" && e.status !== "closed" ? cn(PRIMARY, "min-h-11 px-3 text-[13px]") : SMALL}
                                  onClick={() =>
                                    m.needsNote ? setNote({ esc: e, to: m.to, title: m.label }) : void move(e, m.to)
                                  }
                                >
                                  {m.label}
                                  <span className="sr-only"> {e.case}</span>
                                </button>
                              ))
                            : null}
                        </div>
                      </td>
                    </tr>
                  );
                })}
                {data.items.length === 0 ? (
                  <tr>
                    <td colSpan={6} className={cn(TD, "px-4 py-5 text-ink-muted")}>No escalations in this group.</td>
                  </tr>
                ) : null}
              </tbody>
            </table>
          </div>
          <p className="m-0 border-t border-line px-4 py-3 text-[13px] text-ink-muted">
            Closing a case needs a note (for example &quot;objection raised at collation&quot; or &quot;kept for petition&quot;).
            Every change is kept and recorded in the audit log.
          </p>
        </Panel>
      ) : null}
      {data ? <SourcesNote notice={data.notice} /> : null}

      <NoteDialog
        open={note !== null}
        title={note?.to === "closed" ? `Close ${note.esc.case}` : `Reopen ${note?.esc.case ?? ""}`}
        subject={note ? `${note.esc.polling_unit.name} · ${note.esc.polling_unit.code}` : ""}
        label={note?.to === "closed" ? "Closing note (required)" : "Why reopen it? (required)"}
        what="Recorded with your name and the time. The case history keeps every step."
        confirm={note?.to === "closed" ? "Close case" : "Reopen case"}
        busy={busy !== null}
        error={error}
        onCancel={() => setNote(null)}
        onConfirm={(text) => note && void move(note.esc, note.to, text)}
      />
    </>
  );
}
