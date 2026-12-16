"use client";

import { useEffect, useId, useRef, useState } from "react";
import { TestBadge } from "@/components/test-election";
import { Badge, Button, Field, Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import {
  countLines,
  deleteHeadline,
  deleteProblem,
  filesText,
  tombstoneTitle,
  type DayElection,
  type DeletePlan,
  type ElectionCounts,
  type Tombstone,
} from "@/lib/elections/elections";
import { formatElectionDate } from "@/lib/election-day/day";
import { formatDateTimeLagos } from "@/lib/format/datetime";
import { formatCount } from "@/lib/format/number";
import { INPUT, LABEL, Modal } from "./modal";

function message(e: unknown): string {
  return e instanceof ApiError ? e.message : String(e);
}

/** An election's counts (areas, polling units, agents of each type, what has arrived) and its locks. */
export function ElectionCountsPanel({ election, version }: { election: DayElection; version: number }) {
  const [got, setGot] = useState<{ id: string; v: number; c: ElectionCounts | null; error: string | null } | null>(null);
  useEffect(() => {
    let stale = false;
    api<ElectionCounts>(`/elections/${election.id}/counts`).then(
      (c) => !stale && setGot({ id: election.id, v: version, c, error: null }),
      (e: unknown) => !stale && setGot({ id: election.id, v: version, c: null, error: message(e) }),
    );
    return () => {
      stale = true;
    };
  }, [election.id, version]);
  const c = got?.id === election.id ? got.c : null;
  if (got?.error) return <Notice tone="error">Could not load the counts: {got.error}</Notice>;
  if (!c) return <p className="m-0 text-[14px] text-ink-muted">Loading the counts…</p>;
  return (
    <section aria-label="Counts" className="flex flex-col gap-2">
      <dl className="m-0 grid grid-cols-2 gap-2 text-[14px] sm:grid-cols-4">
        {countLines(c, election.area_path).map((line) => (
          <div key={line.label} className="flex flex-col rounded-xl border border-line-soft px-3 py-2">
            <dt className="text-[12px] text-ink-muted">{line.label}</dt>
            <dd className="m-0 font-mono text-[16px] font-semibold">{formatCount(line.value)}</dd>
          </div>
        ))}
      </dl>
      <p className="m-0 flex flex-wrap items-center gap-2 text-[14px]">
        {c.received ? <Badge tone="warning">Results or photos received</Badge> : <Badge tone="none">Nothing received yet</Badge>}
        {c.party_lock ? <span className="text-ink-secondary">{c.party_lock}</span> : null}
      </p>
      {c.tracked_lock && c.tracked_lock !== c.party_lock ? (
        <p className="m-0 text-[13px] text-ink-muted">{c.tracked_lock}</p>
      ) : null}
    </section>
  );
}

/** Rename an election (a test election keeps "TEST" in front). */
export function RenameDialog({ election, open, onClose }: { election: DayElection; open: boolean; onClose: (changed: boolean) => void }) {
  const id = useId();
  const [name, setName] = useState(election.name);
  const [seen, setSeen] = useState<string | null>(null);
  const key = open ? election.id : null;
  if (key !== seen) {
    setSeen(key);
    setName(election.name);
  }
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim()) return setError("Give the election a name.");
    setBusy(true);
    setError(null);
    try {
      await api(`/elections/${election.id}`, { method: "PATCH", json: { name: name.trim() } });
      onClose(true);
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal open={open} title="Rename the election" onClose={() => onClose(false)} busy={busy}>
      <form onSubmit={save} noValidate className="flex flex-col gap-3">
        <Field id={`${id}-name`} label="Name" value={name} onChange={(e) => setName(e.target.value)}
          hint={election.is_test ? "A test election's name always starts with TEST." : "Shown on every screen and export."} />
        {error ? <Notice tone="error">{error}</Notice> : null}
        <div className="flex flex-wrap-reverse justify-end gap-3">
          <Button variant="secondary" onClick={() => onClose(false)} disabled={busy}>Cancel</Button>
          <Button type="submit" disabled={busy}>{busy ? "Saving…" : "Rename"}</Button>
        </div>
      </form>
    </Modal>
  );
}

/**
 * Delete an election or a whole day (super admins only; the API refuses
 * everyone else). The consequences come first; "Keep it" is the default
 * button; deleting needs the exact name and a reason.
 */
export function DeleteDialog({
  target,
  open,
  onClose,
}: {
  target: { kind: "election" | "day"; id: string } | null;
  open: boolean;
  onClose: (deleted: Tombstone | null) => void;
}) {
  const id = useId();
  const keep = useRef<HTMLButtonElement>(null);
  const [plan, setPlan] = useState<{ key: string; plan: DeletePlan | null; error: string | null } | null>(null);
  const [typed, setTyped] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const key = open && target ? `${target.kind}:${target.id}` : null;
  const [seen, setSeen] = useState<string | null>(null);
  if (key !== seen) {
    setSeen(key);
    setTyped("");
    setReason("");
    setError(null);
  }
  useEffect(() => {
    if (!key || !target) return;
    let stale = false;
    const path = target.kind === "day" ? `/election-days/${target.id}/delete-plan` : `/elections/${target.id}/delete-plan`;
    api<DeletePlan>(path).then(
      (p) => !stale && setPlan({ key, plan: p, error: null }),
      (e: unknown) => !stale && setPlan({ key, plan: null, error: message(e) }),
    );
    return () => {
      stale = true;
    };
  }, [key, target]);
  useEffect(() => {
    // The safe button gets the focus without scrolling: the consequence at the
    // top of the dialog is what must be read first.
    if (!open || !keep.current) return;
    keep.current.focus({ preventScroll: true });
    const box = keep.current.closest("dialog");
    if (box) box.scrollTop = 0;
  }, [open, plan]);
  const p = plan?.key === key ? plan.plan : null;
  const problem = p ? deleteProblem(p, typed, reason) : null;

  async function remove(e: React.FormEvent) {
    e.preventDefault();
    if (!p || problem || !target) return;
    setBusy(true);
    setError(null);
    try {
      const path = target.kind === "day" ? `/election-days/${target.id}/delete` : `/elections/${target.id}/delete`;
      onClose(await api<Tombstone>(path, { method: "POST", json: { confirm_name: typed, reason: reason.trim() } }));
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open={open} title={target?.kind === "day" ? "Delete this election day?" : "Delete this election?"}
      onClose={() => onClose(null)} busy={busy} wide>
      {plan?.error ? <Notice tone="error">{plan.error}</Notice> : null}
      {!p && !plan?.error ? <p className="m-0 text-ink-muted">Working out what would be removed…</p> : null}
      {p ? (
        <form onSubmit={remove} noValidate className="flex flex-col gap-4">
          <p className="m-0 rounded-xl border border-alert bg-alert-bg px-3.5 py-3 text-[15px] font-semibold text-alert-fg">
            {deleteHeadline(p)}
          </p>
          {p.blocker ? (
            <Notice tone="warning">
              <strong>It cannot be deleted now.</strong> {p.blocker}
            </Notice>
          ) : null}
          {p.kind === "day" && p.elections.length ? (
            <div className="flex flex-col gap-1">
              <span className={LABEL}>Elections deleted with the day</span>
              <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[14px]">
                {p.elections.map((e) => (
                  <li key={e.id} className="flex flex-wrap items-center gap-2">
                    {p.is_test ? <TestBadge /> : null}
                    <strong>{e.name}</strong>
                    {e.blocker ? <span className="text-st-flag-fg">{e.blocker}</span> : null}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          <div className="flex flex-col gap-1">
            <span className={LABEL}>What is removed</span>
            {p.lines.length ? (
              <ul className="m-0 grid list-none grid-cols-1 gap-x-6 gap-y-1 p-0 text-[14px] sm:grid-cols-2">
                {p.lines.map((l) => (
                  <li key={l.key} className="flex justify-between gap-3 border-b border-line-soft py-1">
                    <span>{l.label}</span>
                    <span className="font-mono font-semibold">{formatCount(l.count)}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="m-0 text-[14px] text-ink-muted">Nothing has been sent for it yet.</p>
            )}
            <p className="m-0 text-[13px] text-ink-muted">{filesText(p.files)}</p>
          </div>
          <div className="flex flex-col gap-1">
            <span className={LABEL}>Never removed</span>
            <ul className="m-0 pl-5 text-[13px] text-ink-secondary">
              {p.kept.map((k) => <li key={k}>{k}</li>)}
            </ul>
          </div>
          {!p.blocker ? (
            <>
              <Field id={`${id}-name`} label={`Type the ${p.kind === "day" ? "day's" : "election's"} name to confirm: ${p.name}`}
                value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" />
              <div className="flex flex-col gap-1.5">
                <label htmlFor={`${id}-reason`} className={LABEL}>Why is it being deleted?</label>
                <textarea id={`${id}-reason`} rows={2} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)}
                  className={`${INPUT} py-2`} />
              </div>
            </>
          ) : null}
          {error ? <Notice tone="error">{error}</Notice> : null}
          {!p.blocker && problem && (typed || reason) ? <p className="m-0 text-[13px] text-ink-muted">{problem}</p> : null}
          <div className="flex flex-wrap-reverse justify-end gap-3">
            <Button ref={keep} onClick={() => onClose(null)} disabled={busy}>
              {target?.kind === "day" ? "Keep the day" : "Keep the election"}
            </Button>
            {!p.blocker ? (
              <Button type="submit" variant="secondary" disabled={busy || Boolean(problem)}
                className="border-alert bg-alert text-white disabled:bg-transparent disabled:text-alert-fg">
                {busy ? "Deleting…" : "Delete permanently"}
              </Button>
            ) : null}
          </div>
        </form>
      ) : null}
    </Modal>
  );
}

/** Deleted elections and days (super admins): the permanent record, and stored files that could not be removed. */
export function DeletedList({ version }: { version: number }) {
  const [rows, setRows] = useState<Tombstone[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [v, setV] = useState(0);
  useEffect(() => {
    let stale = false;
    api<Tombstone[]>("/election-tombstones").then(
      (r) => !stale && setRows(r),
      (e: unknown) => !stale && setError(message(e)),
    );
    return () => {
      stale = true;
    };
  }, [version, v]);
  async function retry(t: Tombstone) {
    setBusy(t.id);
    try {
      await api(`/election-tombstones/${t.id}/retry-files`, { method: "POST" });
      setV((x) => x + 1);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(null);
    }
  }
  if (!rows || rows.length === 0) return error ? <Notice tone="error">{error}</Notice> : null;
  return (
    <section aria-label="Deleted elections" className="flex min-w-0 flex-col gap-3 rounded-[14px] border border-line bg-surface p-4 sm:p-5">
      <div className="flex flex-col gap-1">
        <h2 className="m-0 text-lg font-extrabold">Deleted elections</h2>
        <p className="m-0 text-[14px] text-ink-secondary">
          The permanent record of every deletion: who, when, why and what was removed. It is never deleted.
        </p>
      </div>
      {error ? <Notice tone="error">{error}</Notice> : null}
      <ul className="m-0 flex list-none flex-col p-0">
        {rows.map((t) => (
          <li key={t.id} className="flex flex-col gap-1 border-t border-line-soft py-2.5 first:border-t-0">
            <span className="flex flex-wrap items-center gap-2 font-bold">
              {t.is_test ? <TestBadge /> : null}
              {tombstoneTitle(t)}
            </span>
            <span className="text-[13px] text-ink-muted">
              {formatElectionDate(t.election_date)} · deleted {formatDateTimeLagos(t.deleted_at)} by {t.deleted_by} · “{t.reason}”
            </span>
            <span className="flex flex-wrap items-center gap-3 text-[13px]">
              {t.files_failed ? <Badge tone="warning">{t.files_note}</Badge> : <span className="text-ink-muted">{t.files_note}</span>}
              {t.files_failed ? (
                <Button variant="secondary" onClick={() => void retry(t)} disabled={busy === t.id}>
                  {busy === t.id ? "Trying…" : "Retry removing the files"}
                </Button>
              ) : null}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
