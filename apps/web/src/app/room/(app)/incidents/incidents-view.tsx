"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { CallLink } from "@/components/agent-call";
import { DangerSoundToggle } from "@/components/danger-banner";
import { ElectionPicker } from "@/components/election-picker";
import { Chip, EscalateDialog, FilterChips, NoteDialog, PRIMARY, SMALL, SourcesNote, TH } from "@/components/inec";
import { Mono, Panel } from "@/components/results";
import { TestBadge } from "@/components/test-election";
import { Notice } from "@/components/ui";
import { api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { formatPhone } from "@/lib/format/phone";
import {
  actionsFor,
  FILTER_IDS,
  incidentsHref,
  severityTone,
  statusTone,
  type Incident,
  type IncidentDetail,
  type IncidentList,
} from "@/lib/incidents/incidents";
import type { Urgency } from "@/lib/inec/inec";
import { useRoomElection } from "@/lib/results/use-room-election";
import { puHref } from "@/lib/review/review";
import { usePolled } from "@/lib/results/use-summary";
import { useMe } from "../room-session";

const TD = "px-3 py-3 align-top border-t border-line";
type Show = (typeof FILTER_IDS)[number];
const isShow = (v: string | null): v is Show => (FILTER_IDS as readonly string[]).includes(v ?? "");
const tone = (t: "danger" | "warning" | "none" | "ok") => (t === "warning" ? "flag" : t);

type Dialog = { kind: "note" | "resolve" | "reopen" | "legal"; incident: Incident } | null;

/** Incidents from the field, worst first: open danger alerts on top (spec 7). */
export function IncidentsView() {
  const me = useMe();
  const params = useSearchParams();
  const router = useRouter();
  const election = useRoomElection(params.get("election"));
  const electionId = election.sample ? null : (election.selected?.id ?? params.get("election"));
  const showParam = params.get("show");
  const show: Show = isShow(showParam) ? showParam : "open";
  const openId = params.get("id");
  const [tick, setTick] = useState(0);
  const q = new URLSearchParams({ show });
  if (electionId) q.set("election", electionId);
  const list = usePolled<IncidentList>(election.ready ? `/incidents?${q}&t=${tick}` : null, undefined, 15_000);
  const detail = usePolled<IncidentDetail>(openId ? `/incidents/${openId}?t=${tick}` : null, undefined, 30_000);
  const data = list.data;
  const shown = detail.data && detail.data.id === openId ? detail.data : null;

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [dialog, setDialog] = useState<Dialog>(null);
  const [done, setDone] = useState<string | null>(null);

  const href = (opts: { show?: Show; id?: string | null }) => {
    const base = incidentsHref({ show: opts.show ?? show, id: opts.id === undefined ? openId : opts.id });
    if (!electionId) return base;
    return `${base}${base.includes("?") ? "&" : "?"}election=${electionId}`;
  };

  async function act(i: Incident, path: string, json?: unknown, message?: string) {
    setBusy(true);
    setError(null);
    try {
      await api(`/incidents/${i.id}/${path}`, { method: "POST", json: json ?? {} });
      setDialog(null);
      setDone(message ?? null);
      setTick((t) => t + 1);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function viewPhoto(photoId: string) {
    setError(null);
    try {
      const link = await api<{ url: string }>(`/incident-photos/${photoId}/view`);
      window.open(link.url, "_blank", "noopener");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  const readOnly = me.role === "legal";

  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-col gap-1.5">
          <span className="text-[13px] font-extrabold uppercase tracking-[0.06em] text-ink-muted">Incidents</span>
          <h1 className="m-0 text-[34px] font-extrabold leading-tight tracking-[-0.7px]">Reports from the field, worst first</h1>
          <p className="m-0 text-[15px] text-ink-muted">
            {data?.day ? <>{data.day.label}. </> : null}
            Danger alerts nobody has taken are on top.{readOnly ? " Legal team: read only." : ""}
          </p>
        </div>
        {/* The legal team cannot list elections: they see the room's current day. */}
        {readOnly ? null : <ElectionPicker selectedId={election.selected?.id ?? null} className="w-full basis-full" />}
      </div>

      {readOnly ? null : <DangerSoundToggle />}
      {data?.day?.is_test ? (
        <div role="note" className="flex items-start gap-2.5 rounded-xl border border-st-flag-line bg-st-flag-bg px-3.5 py-3 text-sm text-st-flag-fg">
          <TestBadge className="mt-0.5" />
          <span><strong>Test day.</strong> These incidents are practice reports, kept apart from the real election day.</span>
        </div>
      ) : null}

      {data ? (
        <FilterChips
          label="Show"
          options={data.filters.map((f) => ({ id: f.id as Show, label: f.label }))}
          value={show}
          counts={Object.fromEntries(data.filters.map((f) => [f.id, f.count]))}
          onPick={(id) => router.push(href({ show: id }))}
        />
      ) : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
      {done ? <Notice tone="ok">{done}</Notice> : null}
      {list.error ? <Notice tone={data ? "warning" : "error"}>Could not load incidents: {list.error}</Notice> : null}
      {!data && !list.error ? <p className="m-0 text-ink-muted">Loading incidents…</p> : null}
      {data && !data.day ? <Notice tone="info">There is no election day to show yet.</Notice> : null}

      {data?.day ? (
        <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_400px]">
          <Panel label="Incidents" className="overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full min-w-[720px] border-collapse text-sm">
                <thead>
                  <tr className="bg-surface-sunken">
                    <th scope="col" className={cn(TH, "pl-4")}>Severity</th>
                    <th scope="col" className={TH}>What happened</th>
                    <th scope="col" className={TH}>Where</th>
                    <th scope="col" className={TH}>Reported</th>
                    <th scope="col" className={cn(TH, "pr-4")}>State</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((i) => {
                    const on = i.id === openId;
                    return (
                      <tr
                        key={i.id}
                        className={cn(on && "bg-surface-sunken", i.kind === "danger" && i.status === "open" && "bg-alert-bg")}
                      >
                        <td className={cn(TD, "pl-4")}>
                          <Chip tone={tone(severityTone(i))}>{i.kind === "danger" ? "DANGER" : i.severity_label.toUpperCase()}</Chip>
                          {i.is_test ? <TestBadge className="ml-1.5" /> : null}
                        </td>
                        <td className={TD}>
                          <Link href={href({ id: i.id })} aria-current={on ? "true" : undefined} className="font-bold text-ink underline-offset-2 hover:underline">
                            {i.title}
                          </Link>
                          <div className="text-xs text-ink-muted">
                            {i.agent.name} · <Mono className="font-medium">{i.ref}</Mono>
                            {i.photos.length ? ` · ${i.photos.length} photo${i.photos.length > 1 ? "s" : ""}` : ""}
                          </div>
                        </td>
                        <td className={TD}>
                          <Mono className="whitespace-nowrap font-medium">{i.pu_code ?? (i.level === "ward" ? i.ward_name : i.lga_name)}</Mono>
                          <div className="text-xs text-ink-muted">{i.lga_name}</div>
                        </td>
                        <td className={TD}><Mono className="font-medium">{i.time_text}</Mono></td>
                        <td className={cn(TD, "pr-4")}>
                          <Chip tone={tone(statusTone(i.status))}>{i.status_label}</Chip>
                          {i.handled_by && i.status !== "open" ? <div className="mt-1 text-xs text-ink-muted">{i.handled_by}</div> : null}
                        </td>
                      </tr>
                    );
                  })}
                  {data.items.length === 0 ? (
                    <tr>
                      <td colSpan={5} className={cn(TD, "px-4 py-5 text-ink-muted")}>No incidents in this group.</td>
                    </tr>
                  ) : null}
                </tbody>
              </table>
            </div>
          </Panel>

          <aside aria-label="Incident detail" className="flex flex-col gap-4 rounded-2xl border border-line bg-surface p-5">
            {!openId ? <p className="m-0 text-ink-muted">Choose an incident to see what was reported and what has been done.</p> : null}
            {openId && detail.error ? <Notice tone="error">{detail.error}</Notice> : null}
            {openId && !shown && !detail.error ? <p className="m-0 text-ink-muted">Loading…</p> : null}
            {shown ? (
              <Detail
                i={shown}
                busy={busy}
                onTake={() => void act(shown, "take", undefined, `You are handling ${shown.ref}.`)}
                onDialog={(kind) => setDialog({ kind, incident: shown })}
                onPhoto={(id) => void viewPhoto(id)}
                onCalled={() => setTick((t) => t + 1)}
              />
            ) : null}
          </aside>
        </div>
      ) : null}
      {data ? <SourcesNote notice={data.notice} /> : null}

      <NoteDialog
        open={dialog !== null && dialog.kind !== "legal"}
        title={dialog?.kind === "resolve" ? `Resolve ${dialog.incident.ref}` : dialog?.kind === "reopen" ? `Reopen ${dialog.incident.ref}` : `Add a note to ${dialog?.incident.ref ?? ""}`}
        subject={dialog ? `${dialog.incident.title} · ${dialog.incident.place}` : ""}
        label={dialog?.kind === "resolve" ? "What was done? (required)" : dialog?.kind === "reopen" ? "Why reopen it? (required)" : "Note (required)"}
        what="Recorded with your name and the time. The incident history keeps every step."
        confirm={dialog?.kind === "resolve" ? "Mark resolved" : dialog?.kind === "reopen" ? "Reopen" : "Add note"}
        busy={busy}
        error={error}
        onCancel={() => setDialog(null)}
        onConfirm={(note) => {
          if (!dialog) return;
          const path = dialog.kind === "resolve" ? "resolve" : dialog.kind === "reopen" ? "reopen" : "notes";
          const msg = dialog.kind === "resolve" ? `${dialog.incident.ref} resolved.` : dialog.kind === "reopen" ? `${dialog.incident.ref} reopened.` : "Note added.";
          void act(dialog.incident, path, { note }, msg);
        }}
      />
      <EscalateDialog
        open={dialog?.kind === "legal"}
        subject={dialog ? `${dialog.incident.ref} · ${dialog.incident.title} · ${dialog.incident.place}` : ""}
        finding={dialog ? { label: dialog.incident.severity_label, text: dialog.incident.description ?? dialog.incident.title, tone: tone(severityTone(dialog.incident)) } : null}
        irevFoundAt={null}
        attached={["The incident report, with the agent's photos (originals, with their SHA-256)", "The incident's timeline and notes"]}
        busy={busy}
        error={error}
        onCancel={() => setDialog(null)}
        onConfirm={(urgency: Urgency, reason: string) => {
          if (!dialog) return;
          const i = dialog.incident;
          setBusy(true);
          setError(null);
          api<{ case: string; created: boolean }>(`/incidents/${i.id}/legal`, { method: "POST", json: { urgency, reason } }).then(
            (r) => {
              setDialog(null);
              setDone(r.created ? `Sent to the legal desk as ${r.case}.` : `Already with the legal desk as ${r.case}.`);
              setTick((t) => t + 1);
            },
            (e: unknown) => setError(e instanceof Error ? e.message : String(e)),
          ).finally(() => setBusy(false));
        }}
      />
    </>
  );
}

function Detail({
  i,
  busy,
  onTake,
  onDialog,
  onPhoto,
  onCalled,
}: {
  i: IncidentDetail;
  busy: boolean;
  onTake: () => void;
  onDialog: (kind: "note" | "resolve" | "reopen" | "legal") => void;
  onPhoto: (id: string) => void;
  onCalled: () => void;
}) {
  const actions = actionsFor(i);
  const timeFormat = new Intl.DateTimeFormat("en-GB", { timeZone: "Africa/Lagos", hour: "2-digit", minute: "2-digit", hour12: false });
  return (
    <>
      <div className="flex flex-col gap-1.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <Chip tone={tone(severityTone(i))}>{i.kind === "danger" ? "DANGER ALERT" : i.severity_label.toUpperCase()}</Chip>
          <Chip tone={tone(statusTone(i.status))}>{i.status_label}</Chip>
          {i.is_test ? <TestBadge /> : null}
        </div>
        <h2 className="m-0 text-xl font-extrabold leading-tight">{i.title}</h2>
        <span className="text-[13px]"><Mono className="font-medium">{i.ref}</Mono> · {i.place}</span>
        <span className="text-[13px] text-ink-muted">
          Reported by {i.agent.name} at <Mono className="font-medium">{i.time_text}</Mono> · {i.position}
        </span>
        {i.clock_ahead ? <span className="text-xs text-ink-muted">The phone&apos;s clock was ahead; the time shown is when it arrived.</span> : null}
        {i.on_ended_assignment ? <span className="text-xs text-ink-muted">Sent just after the agent&apos;s assignment ended.</span> : null}
      </div>

      {i.description ? (
        <div className="flex flex-col gap-1">
          <h3 className="m-0 text-[13px] font-extrabold uppercase tracking-[0.06em] text-ink-muted">What the agent wrote</h3>
          <p className="m-0 text-[15px] leading-snug">{i.description}</p>
        </div>
      ) : null}

      {i.photos_expected > 0 || i.photos.length > 0 ? (
        <div className="flex flex-col gap-1.5">
          <h3 className="m-0 text-[13px] font-extrabold uppercase tracking-[0.06em] text-ink-muted">Photos</h3>
          <div className="flex flex-wrap gap-1.5">
            {i.photos.map((p, n) =>
              p.status === "stored" ? (
                <button key={p.id} type="button" className={SMALL} onClick={() => onPhoto(p.id)}>
                  View photo {n + 1}
                </button>
              ) : (
                <span key={p.id} className="inline-flex min-h-11 items-center text-[13px] text-ink-muted">Photo {n + 1}: {p.status === "missing" ? "never arrived" : "on its way"}</span>
              ),
            )}
            {i.photos.length < i.photos_expected ? (
              <span className="inline-flex min-h-11 items-center text-[13px] text-ink-muted">
                {i.photos_expected - i.photos.length} more on the agent&apos;s phone
              </span>
            ) : null}
          </div>
          <span className="text-xs text-ink-muted">Original files kept; opening one is recorded.</span>
        </div>
      ) : null}

      <div className="flex flex-col gap-1.5">
        <h3 className="m-0 text-[13px] font-extrabold uppercase tracking-[0.06em] text-ink-muted">What has been done</h3>
        <ol className="m-0 flex list-none flex-col gap-1.5 p-0">
          {i.events.map((e, n) => (
            <li key={n} className="flex gap-2.5 text-[13px] leading-snug">
              <Mono className="flex-none font-medium text-ink-muted">{timeFormat.format(new Date(e.at))}</Mono>
              {/* The event's text already quotes its note. */}
              <span>{e.text}</span>
            </li>
          ))}
        </ol>
        {i.escalations.length ? (
          <span className="text-[13px]">
            Legal desk: {i.escalations.map((c) => <Mono key={c} className="mr-1.5 font-medium">{c}</Mono>)}
          </span>
        ) : null}
      </div>

      <div className="flex flex-wrap gap-2">
        {actions.includes("take") ? (
          <button type="button" className={PRIMARY} disabled={busy} onClick={onTake}>I am handling this</button>
        ) : null}
        {i.agent.phone ? (
          <CallLink
            agent={{ id: i.agent.id, name: i.agent.name, phone: i.agent.phone, where: i.place }}
            onLogged={onCalled}
            className={actions.includes("take") ? "border-[1.5px] border-line bg-surface text-ink" : undefined}
          >
            Call agent
          </CallLink>
        ) : null}
        {actions.includes("note") ? <button type="button" className={SMALL} disabled={busy} onClick={() => onDialog("note")}>Add a note</button> : null}
        {actions.includes("resolve") ? <button type="button" className={SMALL} disabled={busy} onClick={() => onDialog("resolve")}>Mark resolved</button> : null}
        {actions.includes("reopen") ? <button type="button" className={SMALL} disabled={busy} onClick={() => onDialog("reopen")}>Reopen</button> : null}
        {actions.includes("legal") ? <button type="button" className={SMALL} disabled={busy} onClick={() => onDialog("legal")}>Send to legal desk</button> : null}
      </div>
      {i.agent.phone ? <span className="text-xs text-ink-muted">Agent: <Mono className="font-medium">{formatPhone(i.agent.phone)}</Mono></span> : null}
      {i.pu_code ? (
        <Link className="text-[13px] font-bold text-brand underline-offset-2 hover:underline" href={puHref(i.pu_code)}>
          Open the polling unit
        </Link>
      ) : null}
    </>
  );
}
