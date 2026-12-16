"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { CallActions, CallHistory } from "@/components/agent-call";
import { PhotoViewer } from "@/components/photo-viewer";
import { ReasonDialog } from "@/components/reason-dialog";
import { AgentReportedNote, Mono, Panel } from "@/components/results";
import { TestBadge } from "@/components/test-election";
import { Badge, Button, Notice } from "@/components/ui";
import { incidentsHref } from "@/lib/incidents/incidents";
import { api, ApiError } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { formatDateTimeLagos } from "@/lib/format/datetime";
import { formatCount } from "@/lib/format/number";
import { formatPhone } from "@/lib/format/phone";
import {
  auditLabel,
  comparisonRows,
  correctedNote,
  editHref,
  isRoomCorrection,
  fieldNames,
  findingLabel,
  kindTone,
  puHref,
  sortFindings,
  statusBadge,
  type ComparisonRow,
  type PuDetail,
  type Reviewed,
  type StaffFinding,
  type StaffResult,
  type PuIncident,
} from "@/lib/review/review";
import { areaResultsHref, locatedHref, locatePath, type Located } from "@/lib/results/national";
import { canCall } from "@/lib/calls/calls";
import { formatElectionDay } from "@/lib/election-day/day";
import { useMe } from "../room-session";
import { areaName } from "@/lib/format/area";

const REFRESH_MS = 30_000;
const H2 = "m-0 text-[15px] font-bold uppercase tracking-[0.6px] text-ink-muted";
const TH = "px-3 py-2.5 text-left text-xs font-bold uppercase tracking-[0.4px] text-ink-muted border-b border-line";
const TD = "px-3 py-2 border-t border-line-soft";
const LINK = "font-bold text-brand underline-offset-2 hover:underline";

function message(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export function PuView() {
  const params = useSearchParams();
  const router = useRouter();
  const code = params.get("code") ?? "";
  const electionParam = params.get("election");
  const path = code ? `/polling-units/${encodeURIComponent(code)}${electionParam ? `?election=${electionParam}` : ""}` : null;

  const [data, setData] = useState<{ path: string; detail: PuDetail } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick((t) => t + 1), []);

  useEffect(() => {
    if (!path) return;
    let stop = false;
    const load = () =>
      api<PuDetail>(path).then(
        (detail) => {
          if (stop) return;
          setData({ path, detail });
          setError(null);
        },
        (e: unknown) => !stop && setError(message(e)),
      );
    void load();
    const timer = setInterval(load, REFRESH_MS);
    return () => {
      stop = true;
      clearInterval(timer);
    };
  }, [path, tick]);

  if (!code) return <Notice tone="warning">No polling unit was chosen. Open one from the review queue or the results.</Notice>;
  const detail = data?.path === path ? data.detail : null;
  if (!detail) {
    return error ? <Notice tone="error">Could not load polling unit {code}: {error}</Notice> : <p className="m-0 text-ink-muted">Loading the polling unit…</p>;
  }

  const selected = detail.elections.find((e) => e.id === detail.selected_election_id) ?? detail.elections[0];
  const result = selected?.result ?? null;
  const badge = statusBadge(selected?.status ?? "not_reported", selected?.status_label);

  return (
    <>
      <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-2 text-sm">
        <Link className={LINK} href={detail.state ? areaResultsHref(selected?.id ?? null, "state", detail.state.id) : `/room/results${selected ? `?election=${selected.id}` : ""}`}>{areaName(detail.state?.name) || "Nigeria"}</Link>
        <span aria-hidden="true" className="text-ink-muted">/</span>
        <Link className={LINK} href={areaResultsHref(selected?.id ?? null, "lga", detail.lga.id)}>{areaName(detail.lga.name)}</Link>
        <span aria-hidden="true" className="text-ink-muted">/</span>
        <Link className={LINK} href={areaResultsHref(selected?.id ?? null, "ward", detail.ward.id)}>{detail.ward.name}</Link>
        <span aria-hidden="true" className="text-ink-muted">/</span>
        <span aria-current="page" className="whitespace-nowrap font-bold">{detail.code}</span>
        <span className="ml-auto">
          <Link className={LINK} href={`/room/flags${selected ? `?election=${selected.id}` : ""}`}>Back to the review queue</Link>
        </span>
      </nav>

      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-col gap-1">
          <span className="text-[13px] font-bold uppercase tracking-[0.6px] text-ink-muted">
            Polling unit · {areaName(detail.lga.name)} LGA · {areaName(detail.ward.name)} ward
          </span>
          <h1 className="m-0 flex flex-wrap items-baseline gap-x-3 text-[28px] font-extrabold leading-tight tracking-[-0.6px]">
            <Mono className="whitespace-nowrap text-[26px]">{detail.code}</Mono>
            <span>{detail.name}</span>
          </h1>
          <span className="text-[13px] text-ink-muted">
            Register held: <Mono>{formatCount(detail.registered_voters_held)}</Mono>
          </span>
        </div>
        <span className={cn("rounded-full px-3 py-1.5 text-sm font-bold", badge.className)}>{badge.label}</span>
      </div>

      {detail.elections.length > 1 ? (
        <div role="tablist" aria-label="Election" className="flex flex-wrap gap-2">
          {detail.elections.map((e) => {
            const b = statusBadge(e.status, e.status_label);
            const current = e.id === selected?.id;
            const inIt = e.in_election !== false;
            return (
              <button
                key={e.id}
                type="button"
                role="tab"
                aria-selected={current}
                onClick={() => {
                  if (inIt) return router.replace(puHref(detail.code, e.id));
                  // Not in this election: the nearest level above the unit that is.
                  api<Located>(locatePath(e.id, "polling_unit", detail.code)).then(
                    (l) => router.push(locatedHref(l)),
                    () => router.push(`/room/results?election=${e.id}`),
                  );
                }}
                className={cn(
                  "inline-flex min-h-11 items-center gap-2 rounded-full px-3.5 text-sm font-semibold",
                  current ? "border-2 border-ink bg-ink text-canvas" : "border-[1.5px] border-line bg-surface text-ink",
                )}
              >
                {e.name}
                {inIt ? (
                  <span className={cn("rounded-full px-2 py-0.5 text-xs font-bold", b.className)}>{b.label}</span>
                ) : (
                  <span className="rounded-full bg-st-none-bg px-2 py-0.5 text-xs font-bold text-st-none-fg">Not in this election</span>
                )}
              </button>
            );
          })}
        </div>
      ) : null}

      <AgentReportedNote />
      {error ? <Notice tone="warning">Could not refresh: {error}</Notice> : null}

      <AgentPanel detail={detail} onCalled={reload} />

      {result ? (
        <ResultSection key={result.id} result={result} subject={`${detail.code} · ${detail.name}`} onChanged={reload} />
      ) : (
        <Panel className="px-6 py-5">
          <p className="m-0 text-[15px]">
            <strong>Not reported.</strong> No result has been sent for this polling unit in {selected?.name ?? "this election"} yet.
          </p>
        </Panel>
      )}
    </>
  );
}

function AgentPanel({ detail, onCalled }: { detail: PuDetail; onCalled: () => void }) {
  const c = detail.check_in;
  const me = useMe();
  const a = detail.agent;
  return (
    <>
    <Panel label="Agent and check-in" className="flex flex-wrap gap-x-10 gap-y-4 px-4 py-5 sm:px-6">
      <div className="flex min-w-[220px] flex-col gap-1.5">
        <h2 className={H2}>Agent</h2>
        {a ? (
          <>
            <span className="text-[17px] font-bold">{a.name}</span>
            {canCall(me.role) ? (
              <CallActions
                agent={{ id: a.id, name: a.name, phone: a.phone, phone_may_be_wrong: a.phone_may_be_wrong,
                         last_call: a.last_call, where: `${detail.code} · ${detail.name}` }}
                onLogged={onCalled}
              />
            ) : a.phone ? (
              <Mono>{formatPhone(a.phone)}</Mono>
            ) : null}
            <span className="text-[13px] text-ink-muted">Assigned {formatDateTimeLagos(a.assigned_at)}</span>
          </>
        ) : (
          <span className="text-[15px] text-ink-muted">No agent is assigned to this polling unit now.</span>
        )}
      </div>
      <div className="flex min-w-[260px] flex-1 flex-col gap-1">
        <h2 className={H2}>Check-in on {formatElectionDay(detail.election_date)}</h2>
        {c ? (
          <>
            <span className="text-[15px]">
              <Badge tone="ok">Arrived</Badge> {c.agent} at <Mono>{formatDateTimeLagos(c.at)}</Mono> (phone clock)
            </span>
            <span className="text-[13px] text-ink-muted">
              {c.position === "far" ? <Badge tone="warning">Far from the PU</Badge> : null} {c.position_note}
            </span>
            {c.taps.length > 0 ? (
              <ul className="m-0 flex list-none flex-wrap gap-x-6 gap-y-1 p-0 text-[15px]">
                {c.taps.map((t) => (
                  <li key={t.kind}>
                    {t.label} <Mono>{formatDateTimeLagos(t.at)}</Mono>
                  </li>
                ))}
              </ul>
            ) : (
              <span className="text-[13px] text-ink-muted">No “Accreditation started” or “Voting started” tap yet.</span>
            )}
          </>
        ) : (
          <span className="text-[15px] text-ink-muted">Not checked in on this date.</span>
        )}
      </div>
    </Panel>
    <IncidentsPanel incidents={detail.incidents ?? []} />
    {canCall(me.role) ? (
      <Panel label="Calls about this polling unit" className="flex flex-col gap-2 px-4 py-5 sm:px-6">
        <h2 className={H2}>Calls (latest 10)</h2>
        <CallHistory calls={detail.calls} agentName={a?.name} />
      </Panel>
    ) : null}
    </>
  );
}

function ResultSection({ result, subject, onChanged }: { result: StaffResult; subject: string; onChanged: () => void }) {
  const me = useMe();
  const [shown, setShown] = useState(result);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [dialog, setDialog] = useState<"rejected" | "reopen" | null>(null);
  const [confirmUnpublish, setConfirmUnpublish] = useState(false);

  // A refresh from the parent replaces what is shown.
  const [seen, setSeen] = useState(result);
  if (seen !== result) {
    setSeen(result);
    setShown(result);
  }

  const v = shown.current_version;
  const rows = comparisonRows(v, shown.ocr);
  const findings = sortFindings(shown.current_findings);

  async function setLive(on: boolean) {
    setBusy(true);
    setProblem(null);
    try {
      const done = await api<StaffResult>(`/results/${shown.id}/${on ? "publish" : "unpublish"}`, {
        method: "POST",
        json: on ? { version_id: v.id } : {},
      });
      setShown(done);
      setConfirmUnpublish(false);
      onChanged();
    } catch (e) {
      setProblem(message(e));
      if (e instanceof ApiError && e.status === 409) onChanged();
    } finally {
      setBusy(false);
    }
  }

  const corrected = correctedNote(v, formatDateTimeLagos);

  async function act(action: "checked" | "rejected" | "reopen", reason?: string) {
    setBusy(true);
    setProblem(null);
    try {
      const done = await api<Reviewed>(`/results/${shown.id}/review`, {
        method: "POST",
        json: { action, version_id: v.id, reason: reason ?? null },
      });
      setShown(done.result);
      setDialog(null);
      onChanged();
    } catch (e) {
      setProblem(message(e));
      if (e instanceof ApiError && e.status === 409) onChanged();
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Panel label="Review" className="flex flex-wrap items-center justify-between gap-4 px-6 py-4">
        <div className="flex flex-col gap-0.5 text-[15px]">
          <span>
            Version <Mono>v{v.version_number}</Mono> ·{" "}
            {isRoomCorrection(v) ? (
              <strong>{corrected}</strong>
            ) : (
              <>
                sent by {v.submitted_by} · received <Mono>{formatDateTimeLagos(v.received_at)}</Mono>
              </>
            )}
          </span>
          {isRoomCorrection(v) && v.change_reason ? (
            <span className="text-[13px]">
              Reason: <q>{v.change_reason}</q>. The agent&apos;s own figures are under History below.
            </span>
          ) : null}
          <span className="text-[13px] text-ink-muted">
            {shown.reviewed_by && shown.reviewed_at
              ? `${statusBadge(shown.status).label} by ${shown.reviewed_by}, ${formatDateTimeLagos(shown.reviewed_at)}.`
              : "No reviewer has decided on this version yet."}{" "}
            Only approved (Checked) results count in the room&apos;s totals. A wrong figure can be edited from the photo; the result then
            needs Approve again.
          </span>
        </div>
        <div className="flex flex-wrap gap-3">
          {shown.can.check ? (
            <Button disabled={busy} onClick={() => void act("checked")}>
              Approve
            </Button>
          ) : null}
          {shown.can.edit && shown.status !== "checked" ? (
            <Link
              href={editHref(shown.id)}
              className="inline-flex min-h-12 items-center rounded-xl border-[1.5px] border-line px-5 text-[15px] font-bold text-ink"
            >
              Edit figures
            </Link>
          ) : null}
          {shown.can.reject ? (
            <button
              type="button"
              disabled={busy}
              onClick={() => setDialog("rejected")}
              className="inline-flex min-h-12 items-center rounded-xl border-[1.5px] border-alert px-5 text-[15px] font-bold text-alert-fg disabled:opacity-60"
            >
              Reject…
            </button>
          ) : null}
          {shown.can.reopen ? (
            <Button variant="secondary" disabled={busy} onClick={() => setDialog("reopen")}>
              Reopen…
            </Button>
          ) : null}
          {!shown.can.check && !shown.can.reject && !shown.can.reopen && !shown.can.edit ? (
            <span className="text-[13px] text-ink-muted">
              {me.role === "coordinator" && shown.status === "rejected"
                ? "Rejected. Only an admin can reopen it."
                : me.role === "coordinator" && shown.status === "checked"
                  ? "Checked. Only an admin can reopen or reject it."
                  : "No review action is open to you on this result."}
            </span>
          ) : null}
        </div>
        {shown.new_findings_since_check?.length ? (
          <Notice tone="warning" className="w-full">
            New findings since check: the system found{" "}
            {findings
              .filter((f) => shown.new_findings_since_check.includes(f.code))
              .map((f) => f.message)
              .filter((m, i, all) => all.indexOf(m) === i)
              .join(" ") || shown.new_findings_since_check.join(", ")}{" "}
            after this result was reviewed. Its status has not changed; look again and mark each flag below.
          </Notice>
        ) : null}
        {problem ? <Notice tone="error" className="w-full">{problem}</Notice> : null}
      </Panel>

      {shown.live ? (
        <Panel label="Live site" className="flex flex-wrap items-center justify-between gap-4 px-6 py-4">
          <div className="flex flex-col gap-0.5 text-[15px]">
            <span className="flex flex-wrap items-center gap-2">
              <Badge tone={shown.live.published ? "ok" : "none"}>{shown.live.published ? "Published" : "Not published"}</Badge>
              <span>{shown.live.label}</span>
            </span>
            <span className="text-[13px] text-ink-muted">
              {shown.live.published && shown.live.published_by && shown.live.published_at
                ? `Published by ${shown.live.published_by}, ${formatDateTimeLagos(shown.live.published_at)}. `
                : ""}
              Party agents see only approved and published results; the election must also be switched on for the live site.
              Editing, rejecting or reopening takes it off again.
            </span>
          </div>
          <div className="flex flex-wrap gap-3">
            {shown.can.publish ? (
              <Button disabled={busy} onClick={() => void setLive(true)}>
                Publish
              </Button>
            ) : null}
            {shown.can.unpublish ? (
              confirmUnpublish ? (
                <span className="flex flex-wrap items-center gap-2 text-[15px]">
                  Take it off the live site?
                  <Button variant="secondary" disabled={busy} onClick={() => void setLive(false)}>
                    Yes, unpublish
                  </Button>
                  <Button variant="secondary" disabled={busy} onClick={() => setConfirmUnpublish(false)}>
                    Keep it
                  </Button>
                </span>
              ) : (
                <Button variant="secondary" disabled={busy} onClick={() => setConfirmUnpublish(true)}>
                  Unpublish…
                </Button>
              )
            ) : null}
          </div>
        </Panel>
      ) : null}

      <div className="flex flex-wrap gap-6">
        <Panel label="Photo" className="flex-[1_1_420px] px-5 py-5">
          <PhotoViewer photoId={v.photo_id} />
        </Panel>
        <Panel label="Figures" className="flex-[1_1_420px] overflow-hidden">
          <div className="flex flex-col gap-1 px-5 pb-3 pt-4">
            <h2 className="m-0 text-base font-extrabold">Figures in EC8A order</h2>
            <p className="m-0 text-[13px] text-ink-muted">
              {isRoomCorrection(v) ? (
                <>
                  <strong className="text-ink">Corrected by situation room</strong> replaces the agent&apos;s figures and is what counts once
                  approved.{" "}
                </>
              ) : (
                <>
                  <strong className="text-ink">Agent-reported</strong> is what the agent confirmed and what counts once approved.{" "}
                </>
              )}
              <strong className="text-ink">Read by the system</strong> is the OCR reading of the photo, for comparison
              only; it never replaces the agent&apos;s figures.
            </p>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[440px] border-collapse text-sm">
              <thead className="bg-surface-sunken">
                <tr>
                  <th scope="col" className={TH}>#</th>
                  <th scope="col" className={TH}>Field</th>
                  <th scope="col" className={`${TH} text-right`}>{isRoomCorrection(v) ? "Corrected" : "Agent-reported"}</th>
                  <th scope="col" className={`${TH} text-right`}>Read by the system</th>
                </tr>
              </thead>
              <tbody>
                {rows.fields.map((r) => <FigureRow key={r.key} r={r} ocr={shown.ocr !== null} />)}
                <tr>
                  <th colSpan={4} scope="colgroup" className="border-t border-line bg-surface-sunken px-3 py-2 text-left text-xs font-bold uppercase tracking-[0.4px] text-ink-muted">
                    Party votes
                  </th>
                </tr>
                {rows.parties.map((r) => <FigureRow key={r.key} r={r} ocr={shown.ocr !== null} />)}
              </tbody>
            </table>
          </div>
          <div className="flex flex-col gap-1 px-5 py-3 text-[13px] text-ink-muted">
            <span>
              S/N: <Mono className="text-ink">{v.sn ?? "—"}</Mono>
              {shown.ocr ? <> · read by the system: <Mono className="text-ink">{shown.ocr.sn ?? "—"}</Mono></> : null}
            </span>
            {shown.ocr ? (
              <span>
                Total under the party table, read by the system: <Mono className="text-ink">{formatCount(shown.ocr.table_total)}</Mono> ·{" "}
                {shown.ocr.model} {shown.ocr.model_version}, {formatDateTimeLagos(shown.ocr.read_at)}
              </span>
            ) : (
              <span>The system has not read this photo yet.</span>
            )}
          </div>
        </Panel>
      </div>

      <FindingsPanel result={shown} findings={findings} onReviewed={(r) => { setShown(r); onChanged(); }} />
      <VersionsPanel result={shown} />
      <HistoryPanel result={shown} />

      <ReasonDialog
        action={dialog ?? "rejected"}
        open={dialog !== null}
        subject={subject}
        busy={busy}
        error={dialog ? problem : null}
        onCancel={() => {
          setDialog(null);
          setProblem(null);
        }}
        onConfirm={(reason) => void act(dialog ?? "rejected", reason)}
      />
    </>
  );
}

function FigureRow({ r, ocr }: { r: ComparisonRow; ocr: boolean }) {
  return (
    <tr className={r.differs ? "bg-st-flag-bg/60" : undefined}>
      <td className={`${TD} font-mono text-ink-muted`}>{r.number}</td>
      <th scope="row" className={`${TD} text-left font-medium`}>{r.label}</th>
      <td className={`${TD} text-right font-mono font-semibold`}>{formatCount(r.agent)}</td>
      <td className={`${TD} text-right font-mono`}>
        {!ocr ? (
          <span className="text-ink-muted">—</span>
        ) : (
          <span className="inline-flex items-center justify-end gap-2">
            {r.unsure ? <Badge tone="warning">Unsure</Badge> : null}
            {r.differs ? <Badge tone="warning">Differs</Badge> : null}
            {r.ocr === null ? <span className="text-ink-muted">Not read</span> : formatCount(r.ocr)}
          </span>
        )}
      </td>
    </tr>
  );
}

function FindingsPanel({
  result,
  findings,
  onReviewed,
}: {
  result: StaffResult;
  findings: StaffFinding[];
  onReviewed: (r: StaffResult) => void;
}) {
  return (
    <Panel label="Checks and red flags" className="flex flex-col gap-3 px-6 py-5">
      <h2 className={H2}>Checks and red flags</h2>
      {findings.length === 0 ? (
        <p className="m-0 text-[15px]">All checks pass on this version.</p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-3 p-0">
          {findings.map((f) => (
            <FindingItem key={f.code} result={result} f={f} onReviewed={onReviewed} />
          ))}
        </ul>
      )}
      <p className="m-0 text-xs text-ink-muted">
        Red flags are our own indicators for reviewers. They are not legal findings, and they never change a figure.
      </p>
    </Panel>
  );
}

function FindingItem({ result, f, onReviewed }: { result: StaffResult; f: StaffFinding; onReviewed: (r: StaffResult) => void }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function decide(decision: "fine" | "escalate") {
    if (decision === "escalate" && !note.trim()) {
      setProblem("Add a note saying why you are escalating this flag.");
      return;
    }
    setBusy(true);
    setProblem(null);
    try {
      const done = await api<Reviewed>(`/results/${result.id}/findings/${encodeURIComponent(f.code)}/review`, {
        method: "POST",
        json: { decision, note: note.trim() || null, version_id: result.current_version.id },
      });
      setNote("");
      onReviewed(done.result);
    } catch (e) {
      setProblem(message(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="flex flex-col gap-2 rounded-xl border border-line px-4 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={kindTone(f.kind)}>{findingLabel(f)}</Badge>
        {f.decision ? (
          <Badge tone={f.decision.decision === "fine" ? "ok" : "danger"}>{f.decision.label}</Badge>
        ) : null}
      </div>
      <p className="m-0 text-[15px]">{f.message}</p>
      {f.fields.length > 0 ? <p className="m-0 text-[13px] text-ink-muted">Fields: {fieldNames(f.fields)}</p> : null}
      {f.related_pu_code ? (
        <p className="m-0 text-[13px] text-ink-muted">
          Related polling unit: <Link className={LINK} href={puHref(f.related_pu_code, result.election_id)}><span className="whitespace-nowrap">{f.related_pu_code}</span></Link>
        </p>
      ) : null}
      {f.decision ? (
        <p className="m-0 text-[13px] text-ink-muted">
          {f.decision.label} by {f.decision.by}, {formatDateTimeLagos(f.decision.at)}
          {f.decision.note ? `: “${f.decision.note}”` : "."}
        </p>
      ) : null}
      {f.needs_human && result.can.review_findings ? (
        <div className="flex flex-wrap items-end gap-2">
          <label className="flex min-w-[240px] flex-1 flex-col gap-1 text-[13px] font-bold">
            Note (kept in the audit log; required to escalate)
            <input
              value={note}
              maxLength={500}
              onChange={(e) => setNote(e.target.value)}
              className="min-h-11 rounded-lg border-[1.5px] border-line bg-surface px-3 text-[15px] font-normal text-ink"
            />
          </label>
          <Button variant="secondary" disabled={busy} onClick={() => void decide("fine")}>
            Looked at, fine
          </Button>
          <Button variant="secondary" disabled={busy} onClick={() => void decide("escalate")}>
            Escalate
          </Button>
        </div>
      ) : null}
      {problem ? <Notice tone="error">{problem}</Notice> : null}
    </li>
  );
}

function VersionsPanel({ result }: { result: StaffResult }) {
  const versions = [...result.versions].reverse();
  return (
    <Panel label="History" className="flex flex-col gap-3 px-6 py-5">
      <h2 className={H2}>History · {versions.length} {versions.length === 1 ? "version" : "versions"}</h2>
      <ol className="m-0 flex list-none flex-col gap-2 p-0">
        {versions.map((v) => {
          const b = statusBadge(v.status, v.status_label);
          return (
            <li key={v.id} className="rounded-xl border border-line px-4 py-3">
              <details>
                <summary className="flex min-h-11 cursor-pointer flex-wrap items-center gap-x-3 gap-y-1 text-[15px]">
                  <Mono>v{v.version_number}</Mono>
                  <span className={cn("rounded-full px-2.5 py-0.5 text-xs font-bold", b.className)}>{b.label}</span>
                  <span>{v.submitted_by}</span>
                  {isRoomCorrection(v) ? <Badge tone="warning">Corrected by situation room</Badge> : <Badge tone="none">Sent by the agent</Badge>}
                  <span className="text-[13px] text-ink-muted">received {formatDateTimeLagos(v.received_at)}</span>
                  {v.id === result.current_version.id ? <Badge tone="none">Current</Badge> : null}
                </summary>
                {v.change_reason ? (
                  <p className="m-0 mt-2 text-[15px]">
                    {isRoomCorrection(v) ? "Reason for the room's edit" : "Correction reason"}: <q>{v.change_reason}</q>
                  </p>
                ) : null}
                {v.on_ended_assignment ? (
                  <p className="m-0 mt-1 text-[13px] text-ink-muted">Sent from the agent&apos;s previous polling unit (within 24 hours).</p>
                ) : null}
                <dl className="m-0 mt-2 grid grid-cols-[repeat(auto-fill,minmax(170px,1fr))] gap-x-6 gap-y-1 text-[13px]">
                  {comparisonRows(v, null).fields.concat(comparisonRows(v, null).parties).map((r) => (
                    <div key={r.key} className="flex justify-between gap-2 border-b border-line-soft py-1">
                      <dt className="text-ink-muted">{r.number ? `${r.number} ` : ""}{r.label}</dt>
                      <dd className="m-0 font-mono font-semibold">{formatCount(r.agent)}</dd>
                    </div>
                  ))}
                </dl>
              </details>
            </li>
          );
        })}
      </ol>
      <p className="m-0 text-xs text-ink-muted">Earlier versions, including the agent&apos;s own, are never changed or deleted. Totals use the current version only, once approved.</p>
    </Panel>
  );
}

function HistoryPanel({ result }: { result: StaffResult }) {
  return (
    <div className="flex flex-wrap gap-6">
      <Panel label="Review history" className="flex flex-[1_1_380px] flex-col gap-3 px-6 py-5">
        <h2 className={H2}>Review history</h2>
        {result.reviews.length === 0 ? (
          <p className="m-0 text-[15px] text-ink-muted">No review actions yet.</p>
        ) : (
          <ol className="m-0 flex list-none flex-col gap-2 p-0">
            {[...result.reviews].reverse().map((r) => (
              <li key={r.id} className="border-b border-line-soft pb-2 text-[15px]">
                <strong>{r.action_label}</strong>
                {r.finding_code ? <span className="text-ink-muted"> (flag {r.finding_code})</span> : null} · v{r.version_number} ·{" "}
                {r.by} ({r.by_role.replace("_", " ")}) ·{" "}
                <span className="text-[13px] text-ink-muted">{formatDateTimeLagos(r.at)}</span>
                {r.note ? <p className="m-0 text-[13px] text-ink-secondary">“{r.note}”</p> : null}
              </li>
            ))}
          </ol>
        )}
      </Panel>
      <Panel label="Audit trail" className="flex flex-[1_1_380px] flex-col gap-3 px-6 py-5">
        <h2 className={H2}>Audit trail</h2>
        <ol className="m-0 flex max-h-[360px] list-none flex-col gap-1.5 overflow-y-auto p-0 text-[13px]">
          {[...result.audit].reverse().map((a, i) => (
            <li key={`${a.at}-${i}`} className="flex flex-wrap gap-x-2 border-b border-line-soft pb-1.5">
              <span className="font-mono text-ink-muted">{formatDateTimeLagos(a.at)}</span>
              <span className="font-semibold">{auditLabel(a.action)}</span>
              <span className="text-ink-muted">by {a.by}</span>
            </li>
          ))}
        </ol>
      </Panel>
    </div>
  );
}

/** Incidents reported at this polling unit on the day (agent-reported, not verified). */
function IncidentsPanel({ incidents }: { incidents: PuIncident[] }) {
  return (
    <Panel label="Incidents at this polling unit" className="flex flex-col gap-2 px-4 py-5 sm:px-6">
      <h2 className={H2}>Incidents · {incidents.length}</h2>
      {incidents.length === 0 ? (
        <span className="text-[15px] text-ink-muted">No incident reported here on this day.</span>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {incidents.map((i) => (
            <li key={i.id} className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1 text-[15px]">
              <Badge tone={i.kind === "danger" || i.severity === "critical" ? "danger" : i.severity === "serious" ? "warning" : "none"}>
                {i.kind === "danger" ? "Danger" : i.severity_label}
              </Badge>
              {i.is_test ? <TestBadge /> : null}
              <Link href={incidentsHref({ show: "all", id: i.id })} className="font-bold text-ink underline-offset-2 hover:underline">
                {i.title}
              </Link>
              <span className="text-[13px] text-ink-muted">
                <Mono>{i.ref}</Mono> · {i.agent} at <Mono>{i.time_text}</Mono>
                {i.photos ? ` · ${i.photos} photo${i.photos > 1 ? "s" : ""}` : ""} · {i.status_label}
                {i.handled_by ? ` (${i.handled_by})` : ""}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
