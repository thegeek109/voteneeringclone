"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { PhotoViewer } from "@/components/photo-viewer";
import { AgentReportedNote, Mono, Panel } from "@/components/results";
import { Badge, Button, Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { FIELD_KEYS, ownChecks, partyKey } from "@/lib/ec8a/checks";
import { formatDateTimeLagos } from "@/lib/format/datetime";
import { formatCount } from "@/lib/format/number";
import {
  boxValue,
  changedKeys,
  correctedNote,
  draftFrom,
  editBody,
  editProblem,
  FIELD_LABELS,
  kindTone,
  KIND_LABEL,
  latestAgentVersion,
  MAX_REASON,
  partyLabel,
  puHref,
  sortFindings,
  statusBadge,
  type EditDraft,
  type StaffResult,
} from "@/lib/review/review";

const TH = "px-3 py-2.5 text-left text-xs font-bold uppercase tracking-[0.4px] text-ink-muted border-b border-line";
const TD = "px-3 py-2 border-t border-line-soft align-middle";
const LINK = "font-bold text-brand underline-offset-2 hover:underline";

function message(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

/**
 * The review queue's edit screen: the photo, the agent's figures, the
 * system's reading and boxes for the room's figures, side by side in EC8A
 * order. Saving makes a new version ("Corrected by situation room"); the
 * agent's versions stay under History on the PU page. Checks warn, never block.
 */
export function EditView() {
  const params = useSearchParams();
  const id = params.get("result") ?? "";
  const [loaded, setLoaded] = useState<{ id: string; result: StaffResult } | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!id) return;
    let stop = false;
    api<StaffResult>(`/results/${encodeURIComponent(id)}`).then(
      (result) => !stop && setLoaded({ id, result }),
      (e: unknown) => !stop && setError(message(e)),
    );
    return () => {
      stop = true;
    };
  }, [id]);

  if (!id) return <Notice tone="warning">No result was chosen. Open one from the review queue.</Notice>;
  const result = loaded?.id === id ? loaded.result : null;
  if (!result) {
    return error ? <Notice tone="error">Could not load the result: {error}</Notice> : <p className="m-0 text-ink-muted">Loading the result…</p>;
  }
  // A new key per loaded version: a retry of the same save repeats it unchanged.
  return <Editor key={result.current_version.id} initial={result} />;
}

function Editor({ initial }: { initial: StaffResult }) {
  const [result, setResult] = useState(initial);
  const v = result.current_version;
  const agent = latestAgentVersion(result);
  const ocr = result.ocr;
  const [draft, setDraft] = useState<EditDraft>(() => draftFrom(v));
  const [key] = useState(() => crypto.randomUUID());
  const [busy, setBusy] = useState(false);
  const [tried, setTried] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [saved, setSaved] = useState<StaffResult | null>(null);

  const changed = new Set(changedKeys(v, draft));
  const blocker = editProblem(v, draft);
  const figures = {
    fields: Object.fromEntries(FIELD_KEYS.map((k) => [k, boxValue(draft.fields[k] ?? "")])) as Record<(typeof FIELD_KEYS)[number], number | null>,
    parties: Object.fromEntries(v.figures.parties.map((p) => [p.code, boxValue(draft.parties[p.code] ?? "")])),
  };
  const warnings = ownChecks(figures, { registerHeld: result.registered_voters_held });
  const ocrParties = new Map((ocr?.parties ?? []).map((p) => [p.code, p.votes]));
  const agentParties = new Map((agent?.figures.parties ?? []).map((p) => [p.code, p.votes]));
  const subject = `${result.pu_code} ${result.pu_name}`;
  const badge = statusBadge(result.status, result.status_label);

  async function save() {
    setTried(true);
    if (blocker) return;
    setBusy(true);
    setProblem(null);
    try {
      const done = await api<StaffResult>(`/results/${result.id}/room-correction`, {
        method: "POST",
        json: editBody(v, draft, key),
      });
      setSaved(done);
    } catch (e) {
      setProblem(message(e));
      if (e instanceof ApiError && e.status === 409) {
        // Someone else changed it: show what is there now.
        api<StaffResult>(`/results/${result.id}`).then(setResult, () => undefined);
      }
    } finally {
      setBusy(false);
    }
  }

  const head = (
    <>
      <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-2 text-sm">
        <Link className={LINK} href={`/room/flags?election=${result.election_id}`}>Review queue</Link>
        <span aria-hidden="true" className="text-ink-muted">/</span>
        <Link className={LINK} href={puHref(result.pu_code, result.election_id)}>{result.pu_code}</Link>
        <span aria-hidden="true" className="text-ink-muted">/</span>
        <span aria-current="page" className="font-bold">Edit figures</span>
      </nav>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-col gap-1">
          <span className="text-[13px] font-bold uppercase tracking-[0.6px] text-ink-muted">
            Edit result · {result.lga.name} LGA · {result.ward.name} ward
          </span>
          <h1 className="m-0 flex flex-wrap items-baseline gap-x-3 text-[28px] font-extrabold leading-tight tracking-[-0.6px]">
            <Mono className="whitespace-nowrap text-[26px]">{result.pu_code}</Mono>
            <span>{result.pu_name}</span>
          </h1>
        </div>
        <span className={cn("rounded-full px-3 py-1.5 text-sm font-bold", badge.className)}>{badge.label}</span>
      </div>
    </>
  );

  if (saved) {
    const sv = saved.current_version;
    const found = sortFindings(saved.current_findings).filter((f) => f.kind !== "info");
    return (
      <>
        {head}
        <Panel label="Saved" className="flex flex-col gap-3 px-6 py-5">
          <h2 className="m-0 text-lg font-extrabold">Saved as version v{sv.version_number}</h2>
          <p className="m-0 text-[15px]">
            {correctedNote(sv, formatDateTimeLagos)}. These figures now replace the agent&apos;s everywhere they are shown
            and counted; the agent&apos;s version stays under History on the polling-unit page.
          </p>
          <Notice tone="warning">
            It still needs Approve before it counts in the room&apos;s totals or can be published. Status now:{" "}
            <strong>{statusBadge(saved.status, saved.status_label).label}</strong>.
          </Notice>
          {found.length ? (
            <div className="flex flex-col gap-1.5">
              <span className="text-[13px] font-bold text-ink-muted">The checks found:</span>
              <ul className="m-0 flex list-none flex-col gap-1 p-0">
                {found.map((f) => (
                  <li key={f.code} className="flex flex-wrap items-start gap-2 text-[15px]">
                    <Badge tone={kindTone(f.kind)}>{KIND_LABEL[f.kind] ?? f.kind}</Badge>
                    <span className="min-w-0 flex-1">{f.message}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <p className="m-0 text-[15px] text-ink-muted">All checks pass on the new figures.</p>
          )}
          <div className="flex flex-wrap gap-3">
            <Link href={puHref(saved.pu_code, saved.election_id)} className="inline-flex min-h-12 items-center rounded-xl bg-brand px-5 text-[15px] font-bold text-on-brand">
              Open {saved.pu_code} to approve
            </Link>
            <Link href={`/room/flags?election=${saved.election_id}`} className="inline-flex min-h-12 items-center rounded-xl border-[1.5px] border-line px-5 text-[15px] font-bold text-ink">
              Back to the review queue
            </Link>
          </div>
        </Panel>
      </>
    );
  }

  if (!result.can.edit) {
    return (
      <>
        {head}
        <Notice tone="warning">
          {result.status === "rejected"
            ? "This result was rejected. Reopen it on the polling-unit page before editing."
            : "You cannot edit this result."}
        </Notice>
      </>
    );
  }

  const cellInput = (k: string, value: string, set: (s: string) => void, label: string) => (
    <input
      aria-label={`${label}, corrected figure`}
      inputMode="numeric"
      autoComplete="off"
      value={value}
      onChange={(e) => set(e.target.value.replace(/[^\d]/g, ""))}
      className={cn(
        "h-11 w-28 rounded-lg border-[1.5px] bg-surface px-3 text-right font-mono text-[15px] font-semibold text-ink",
        boxValue(value) === null ? "border-alert" : changed.has(k) ? "border-st-flag-line" : "border-line",
      )}
    />
  );

  return (
    <>
      {head}
      <Notice tone="info">
        Change only what the photo shows. Saving makes a new version marked <strong>Corrected by situation room</strong>{" "}
        with your name and reason; it replaces the agent&apos;s figures in the queue, results, PU page, live site and exports. The
        agent&apos;s version and the system&apos;s reading are kept unchanged. The result then needs Approve again.
      </Notice>
      {correctedNote(v, formatDateTimeLagos) ? (
        <Notice tone="warning">This result was already edited: {correctedNote(v, formatDateTimeLagos)}. The boxes hold those figures.</Notice>
      ) : null}

      <div className="flex flex-wrap gap-6">
        <Panel label="Photo" className="flex-[1_1_420px] self-start px-5 py-5 xl:sticky xl:top-4">
          <PhotoViewer photoId={v.photo_id} />
        </Panel>
        <Panel label="Figures" className="flex-[1_1_560px] overflow-hidden">
          <div className="flex flex-col gap-1 px-5 pb-3 pt-4">
            <h2 className="m-0 text-base font-extrabold">Figures in EC8A order</h2>
            <p className="m-0 text-[13px] text-ink-muted">
              <strong className="text-ink">Agent sent</strong> is the agent&apos;s own version
              {agent ? ` (v${agent.version_number}, ${agent.submitted_by})` : ""}.{" "}
              <strong className="text-ink">Read by the system</strong> is the OCR reading, for comparison only.
            </p>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[560px] border-collapse text-sm">
              <thead className="bg-surface-sunken">
                <tr>
                  <th scope="col" className={TH}>#</th>
                  <th scope="col" className={TH}>Field</th>
                  <th scope="col" className={`${TH} text-right`}>Agent sent</th>
                  <th scope="col" className={`${TH} text-right`}>Read by the system</th>
                  <th scope="col" className={`${TH} text-right`}>Corrected figure</th>
                </tr>
              </thead>
              <tbody>
                {FIELD_KEYS.map((k, i) => {
                  const read = ocr ? ocr.fields[k] ?? null : undefined;
                  return (
                    <tr key={k} className={changed.has(k) ? "bg-st-flag-bg/50" : undefined}>
                      <td className={`${TD} font-mono text-ink-muted`}>{i + 1}</td>
                      <th scope="row" className={`${TD} text-left font-medium`}>{FIELD_LABELS[k]}</th>
                      <td className={`${TD} text-right font-mono`}>{formatCount(agent?.figures.fields[k] ?? null)}</td>
                      <td className={`${TD} text-right font-mono`}>
                        <OcrCell read={read} unsure={Boolean(ocr?.unsure.includes(k))} />
                      </td>
                      <td className={`${TD} text-right`}>
                        {cellInput(k, draft.fields[k] ?? "", (s) => setDraft((d) => ({ ...d, fields: { ...d.fields, [k]: s } })), FIELD_LABELS[k])}
                      </td>
                    </tr>
                  );
                })}
                <tr>
                  <th colSpan={5} scope="colgroup" className="border-t border-line bg-surface-sunken px-3 py-2 text-left text-xs font-bold uppercase tracking-[0.4px] text-ink-muted">
                    Party votes
                  </th>
                </tr>
                {v.figures.parties.map((p) => {
                  const k = partyKey(p.code);
                  const read = ocr ? ocrParties.get(p.code) ?? null : undefined;
                  return (
                    <tr key={p.code} className={changed.has(k) ? "bg-st-flag-bg/50" : undefined}>
                      <td className={TD} />
                      <th scope="row" className={`${TD} text-left font-medium`}>{partyLabel(p.code)}</th>
                      <td className={`${TD} text-right font-mono`}>{formatCount(agentParties.get(p.code) ?? null)}</td>
                      <td className={`${TD} text-right font-mono`}>
                        <OcrCell read={read} unsure={Boolean(ocr?.unsure.includes(k))} />
                      </td>
                      <td className={`${TD} text-right`}>
                        {cellInput(k, draft.parties[p.code] ?? "", (s) => setDraft((d) => ({ ...d, parties: { ...d.parties, [p.code]: s } })), partyLabel(p.code))}
                      </td>
                    </tr>
                  );
                })}
                <tr className={changed.has("sn") ? "bg-st-flag-bg/50" : undefined}>
                  <td className={TD} />
                  <th scope="row" className={`${TD} text-left font-medium`}>S/N</th>
                  <td className={`${TD} text-right font-mono`}>{agent?.sn ?? "—"}</td>
                  <td className={`${TD} text-right font-mono`}>{ocr ? ocr.sn ?? "Not read" : "—"}</td>
                  <td className={`${TD} text-right`}>
                    <input
                      aria-label="S/N, corrected"
                      autoComplete="off"
                      maxLength={30}
                      value={draft.sn}
                      onChange={(e) => setDraft((d) => ({ ...d, sn: e.target.value }))}
                      className="h-11 w-28 rounded-lg border-[1.5px] border-line bg-surface px-3 text-right font-mono text-[15px] font-semibold text-ink"
                    />
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          {ocr ? null : <p className="m-0 px-5 py-3 text-[13px] text-ink-muted">The system has not read this photo yet.</p>}
        </Panel>
      </div>

      <Panel label="Checks" className="flex flex-col gap-2 px-6 py-5">
        <h2 className="m-0 text-[15px] font-bold uppercase tracking-[0.6px] text-ink-muted">Checks on the corrected figures</h2>
        {warnings.length === 0 ? (
          <p className="m-0 text-[15px] text-st-ok-fg">The arithmetic checks pass.</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-1 p-0">
            {sortFindings(warnings).map((f) => (
              <li key={f.code} className="flex flex-wrap items-start gap-2 text-[15px]">
                <Badge tone={kindTone(f.kind)}>{KIND_LABEL[f.kind] ?? f.kind}</Badge>
                <span className="min-w-0 flex-1">{f.message}</span>
              </li>
            ))}
          </ul>
        )}
        <p className="m-0 text-[13px] text-ink-muted">
          A failed check is a warning: it never blocks saving and never changes a figure. The server runs every check again when you save.
        </p>
      </Panel>

      <Panel label="Save" className="flex flex-col gap-3 px-6 py-5">
        <div className="flex flex-col gap-1.5">
          <label htmlFor="edit-reason" className="text-[15px] font-bold">Why are you changing the figures?</label>
          <textarea
            id="edit-reason"
            value={draft.reason}
            maxLength={MAX_REASON}
            rows={2}
            required
            placeholder="For example: the agent typed 381 for APC; the sheet says 318."
            onChange={(e) => setDraft((d) => ({ ...d, reason: e.target.value }))}
            className="min-h-20 rounded-xl border-[1.5px] border-line bg-surface px-3 py-2.5 text-[15px] text-ink"
          />
        </div>
        <span className="text-[13px] text-ink-muted">
          {changed.size === 0 ? "No figure changed yet." : `${changed.size} ${changed.size === 1 ? "box" : "boxes"} changed.`} Editing as version{" "}
          v{v.version_number} of {subject}.
        </span>
        {tried && blocker ? <Notice tone="warning">{blocker}</Notice> : null}
        {problem ? <Notice tone="error">{problem}</Notice> : null}
        <div className="flex flex-wrap gap-3">
          <Button disabled={busy} onClick={() => void save()}>
            {busy ? "Saving…" : "Save corrected figures"}
          </Button>
          <Link href={`/room/flags?election=${result.election_id}`} className="inline-flex min-h-12 items-center rounded-xl border-[1.5px] border-line px-5 text-[15px] font-bold text-ink">
            Cancel
          </Link>
        </div>
      </Panel>
      <AgentReportedNote />
    </>
  );
}

function OcrCell({ read, unsure }: { read: number | null | undefined; unsure: boolean }) {
  if (read === undefined) return <span className="text-ink-muted">—</span>;
  return (
    <span className="inline-flex items-center justify-end gap-2">
      {unsure ? <Badge tone="warning">Unsure</Badge> : null}
      {read === null ? <span className="text-ink-muted">Not read</span> : formatCount(read)}
    </span>
  );
}
