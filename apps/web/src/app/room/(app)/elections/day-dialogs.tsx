"use client";

import { useId, useState } from "react";
import { TestBadge, TEST_NOTICE } from "@/components/test-election";
import { Button, Field, Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import {
  AREA_NOUN_PLURAL,
  dayBody,
  dayFormProblem,
  dayFormWarnings,
  defaultPartySource,
  ELECTION_TYPES,
  parsePartiesText,
  previewText,
  statesChoice,
  type ElectionPreview,
  parseStates,
  partiesText,
  toLagosInput,
  type DayElection,
  type DayForm,
  type ElectionDay,
  type ElectionTypeKey,
} from "@/lib/elections/elections";
import { INPUT, LABEL, Modal } from "./modal";

/** One id per opening of a dialog, made on the first press: a second press or a retry sends the same one. */
function requestIdOnce(current: string, set: (v: string) => void): string {
  if (current) return current;
  const made = globalThis.crypto.randomUUID();
  set(made);
  return made;
}

function message(e: unknown): string {
  return e instanceof ApiError ? e.message : String(e);
}

function Actions({ busy, onCancel, submit }: { busy: boolean; onCancel: () => void; submit: string }) {
  return (
    <div className="flex flex-wrap-reverse justify-end gap-3">
      <Button variant="secondary" onClick={onCancel} disabled={busy}>
        Cancel
      </Button>
      <Button type="submit" disabled={busy}>
        {busy ? "Saving…" : submit}
      </Button>
    </div>
  );
}

/** Create a day, or edit one (name, date, check-in start, late time, results close). */
export function DayDialog({
  day,
  days = [],
  open,
  onClose,
}: {
  day: ElectionDay | null; // null: a new day
  /** Every day, for "Copy the party list from" (a new day only). */
  days?: ElectionDay[];
  open: boolean;
  onClose: (saved: ElectionDay | null) => void;
}) {
  const id = useId();
  const blank: DayForm = { name: "", date: "", startsAt: "", lateAt: "", endsAt: "" };
  const fromDay = (d: ElectionDay): DayForm => ({
    name: d.name, date: d.date, startsAt: toLagosInput(d.starts_at), lateAt: toLagosInput(d.late_at),
    endsAt: toLagosInput(d.ends_at),
  });
  const [form, setForm] = useState<DayForm>(day ? fromDay(day) : blank);
  const [seenKey, setSeenKey] = useState<string | null>(null);
  const key = open ? (day?.id ?? "new") : null;
  const [copyFrom, setCopyFrom] = useState("");
  // One request id per opening: pressing Create twice (or a retry) never makes two days.
  const [requestId, setRequestId] = useState("");
  if (key !== seenKey) {
    // A different day (or a fresh open): start from it.
    setSeenKey(key);
    setForm(day ? fromDay(day) : blank);
    setCopyFrom(defaultPartySource(days)?.id ?? "");
    setRequestId("");
  }
  const [isTest, setIsTest] = useState(false);
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const problem = dayFormProblem(form);
  // Warnings only: the day can still be saved.
  const warnings = problem ? [] : dayFormWarnings(form);
  const set = (k: keyof DayForm, v: string) => setForm((f) => ({ ...f, [k]: v }));

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setTried(true);
    if (problem) return;
    setBusy(true);
    setError(null);
    try {
      const saved = await api<ElectionDay>(day ? `/election-days/${day.id}` : "/election-days", {
        method: day ? "PATCH" : "POST",
        // The test tick is set once, when the day is created; it cannot be changed later.
        json: day
          ? dayBody(form)
          : {
              ...dayBody(form), is_test: isTest, request_id: requestIdOnce(requestId, setRequestId),
              ...(copyFrom ? { parties_from_day_id: copyFrom } : {}),
            },
      });
      setTried(false);
      setIsTest(false);
      onClose(saved);
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open={open} title={day ? "Edit the election day" : "New election day"} onClose={() => onClose(null)} busy={busy}>
      <form onSubmit={save} noValidate className="flex flex-col gap-4">
        {day?.is_test ? (
          <p className="m-0 flex flex-wrap items-center gap-2 text-[14px] text-st-flag-fg">
            <TestBadge /> A test day. That cannot be changed.
          </p>
        ) : null}
        {!day ? (
          <label className="flex min-h-11 cursor-pointer items-start gap-3 rounded-xl border-[1.5px] border-st-flag-line bg-st-flag-bg px-3 py-3 text-st-flag-fg">
            <input type="checkbox" checked={isTest} onChange={(e) => setIsTest(e.target.checked)}
              className="mt-0.5 size-5 flex-none accent-amber-600" />
            <span className="flex flex-col gap-1">
              <span className="flex items-center gap-2 text-[15px] font-bold">
                <TestBadge /> Test day (a rehearsal with synthetic data)
              </span>
              <span className="text-[13px]">
                Set now and never changed. {TEST_NOTICE} A test day cannot share a date or overlap the times of a real
                election day, is never the current day, and its name starts with TEST.
              </span>
            </span>
          </label>
        ) : null}
        <Field id={`${id}-name`} label="Name" value={form.name} onChange={(e) => set("name", e.target.value)}
          placeholder="Presidential & National Assembly" />
        <Field id={`${id}-date`} label="Date" type="date" mono value={form.date} onChange={(e) => set("date", e.target.value)} />
        {!day ? (
          <div className="flex flex-col gap-1.5">
            <label htmlFor={`${id}-copy`} className={LABEL}>Copy the party list from</label>
            <select id={`${id}-copy`} className={INPUT} value={copyFrom} onChange={(e) => setCopyFrom(e.target.value)}>
              {days.filter((d) => d.parties.length > 0).map((d) => (
                <option key={d.id} value={d.id}>{d.is_test ? `${d.label} (test)` : d.label} · {d.parties.length} parties</option>
              ))}
              {days.every((d) => d.parties.length === 0) ? <option value="">No day has a party list yet</option> : null}
            </select>
            <span className="text-[13px] text-ink-muted">
              In its ballot order. You can change the order and the list afterwards, until results or photos arrive.
            </span>
          </div>
        ) : null}
        <fieldset className="m-0 flex flex-col gap-3 rounded-xl border border-line-soft bg-surface-sunken p-3">
          <legend className={`${LABEL} px-1`}>Times (Lagos). Empty: 06:00, 09:00, next day 12:00</legend>
          {([
            ["startsAt", "Check-in opens"],
            ["lateAt", "Late from (the “not arrived” list)"],
            ["endsAt", "Results close"],
          ] as const).map(([k, label]) => (
            <div key={k} className="flex flex-col gap-1.5">
              <label htmlFor={`${id}-${k}`} className={LABEL}>
                {label}
              </label>
              <input id={`${id}-${k}`} type="datetime-local" className={`${INPUT} font-mono`} value={form[k]}
                onChange={(e) => set(k, e.target.value)} />
            </div>
          ))}
        </fieldset>
        <p className="m-0 text-[13px] text-ink-muted">
          Agents can check in and see the day&apos;s forms from check-in to results close, across midnight. Results
          sent after the close are still kept, marked “sent after the deadline”.
        </p>
        {tried && problem ? <Notice tone="warning">{problem}</Notice> : null}
        {warnings.length > 0 ? (
          <Notice tone="warning">
            <span className="flex flex-col gap-1">
              <strong>Check the times. You can still save.</strong>
              {warnings.map((w) => (
                <span key={w}>{w}</span>
              ))}
            </span>
          </Notice>
        ) : null}
        {error ? <Notice tone="error">{error}</Notice> : null}
        <Actions busy={busy} onCancel={() => onClose(null)} submit={day ? "Save" : "Create day"} />
      </form>
    </Modal>
  );
}

/** The day's parties in ballot order, one per line. */
export function PartiesDialog({
  day,
  days = [],
  lock = null,
  open,
  onClose,
}: {
  day: ElectionDay;
  /** Other days whose list can be copied in. */
  days?: ElectionDay[];
  /** Why the list can no longer change (results or photos have arrived), or null. */
  lock?: string | null;
  open: boolean;
  onClose: (saved: ElectionDay | null) => void;
}) {
  const id = useId();
  const [text, setText] = useState(partiesText(day.parties));
  const [seen, setSeen] = useState<string | null>(null);
  const key = open ? day.id + day.parties.length : null;
  if (key !== seen) {
    setSeen(key);
    setText(partiesText(day.parties));
  }
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const parsed = parsePartiesText(text);
  const others = days.filter((d) => d.id !== day.id && d.parties.length > 0);
  const [source, setSource] = useState("");

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (parsed.problems.length || lock) return;
    setBusy(true);
    setError(null);
    try {
      onClose(await api<ElectionDay>(`/election-days/${day.id}/parties`, { method: "PUT", json: { parties: parsed.parties } }));
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open={open} title="Parties on the ballot" onClose={() => onClose(null)} busy={busy} wide>
      <form onSubmit={save} noValidate className="flex flex-col gap-3">
        <p className="m-0 text-[14px] text-ink-secondary">
          The registered parties for <strong>{day.label}</strong>, one per line, in ballot order (the order of the rows on
          Form EC8A): the code, then the name. Every election on this day uses this list; each keeps its own tracked
          parties.
        </p>
        {lock ? (
          <Notice tone="warning">
            <strong>Locked.</strong> {lock}
          </Notice>
        ) : null}
        {!lock && others.length ? (
          <div className="flex flex-wrap items-end gap-2">
            <div className="flex min-w-0 flex-1 basis-[260px] flex-col gap-1.5">
              <label htmlFor={`${id}-source`} className={LABEL}>Copy another day&apos;s list</label>
              <select id={`${id}-source`} className={INPUT} value={source} onChange={(e) => setSource(e.target.value)}>
                <option value="">Choose a day</option>
                {others.map((d) => <option key={d.id} value={d.id}>{d.label} · {d.parties.length} parties</option>)}
              </select>
            </div>
            <Button variant="secondary" disabled={!source}
              onClick={() => setText(partiesText(others.find((d) => d.id === source)?.parties ?? []))}>
              Use this list
            </Button>
          </div>
        ) : null}
        <label htmlFor={`${id}-list`} className={LABEL}>
          Parties ({parsed.parties.length})
        </label>
        <textarea id={`${id}-list`} rows={12} value={text} onChange={(e) => setText(e.target.value)} readOnly={Boolean(lock)}
          className="w-full rounded-xl border-[1.5px] border-line bg-surface px-3 py-2 font-mono text-[14px] text-ink" />
        {parsed.problems.length ? (
          <Notice tone="warning">
            <ul className="m-0 pl-4">{parsed.problems.slice(0, 5).map((p) => <li key={p}>{p}</li>)}</ul>
          </Notice>
        ) : null}
        {error ? <Notice tone="error">{error}</Notice> : null}
        {lock ? (
          <div className="flex justify-end">
            <Button variant="secondary" onClick={() => onClose(null)}>Close</Button>
          </div>
        ) : (
          <Actions busy={busy} onCancel={() => onClose(null)} submit="Save parties" />
        )}
      </form>
    </Modal>
  );
}

/** Add an election by type: its areas come from the type. */
export function AddElectionDialog({
  day,
  open,
  onClose,
}: {
  day: ElectionDay;
  open: boolean;
  onClose: (saved: ElectionDay | null) => void;
}) {
  const id = useId();
  const [choice, setChoice] = useState<ElectionTypeKey | "">("");
  const [name, setName] = useState("");
  // Limit to some states: any test election (e.g. a Plateau-only test); a real
  // Governorship or State House of Assembly election (the other states left out).
  const [states, setStates] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<{ key: string; p: ElectionPreview | null; error: string | null } | null>(null);
  const [requestId, setRequestId] = useState("");
  const [seen, setSeen] = useState<string | null>(null);
  const openKey = open ? day.id : null;
  if (openKey !== seen) {
    setSeen(openKey);
    setChoice("");
    setName("");
    setStates("");
    setPreview(null);
    setError(null);
    setRequestId("");
  }
  const missing = ELECTION_TYPES.filter((t) => day.types_missing.includes(t.key));
  const allowStates = statesChoice(choice, Boolean(day.is_test));
  const limited = allowStates ? parseStates(states) : [];
  const previewKey = `${choice}|${name.trim()}|${limited.join(",")}`;

  async function check() {
    if (!choice) return;
    const q = new URLSearchParams({ type: choice, states: limited.join(",") });
    if (name.trim()) q.set("name", name.trim());
    try {
      const p = await api<ElectionPreview>(`/election-days/${day.id}/elections/preview?${q.toString()}`);
      setPreview({ key: previewKey, p, error: null });
    } catch (err) {
      setPreview({ key: previewKey, p: null, error: message(err) });
    }
  }

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!choice) return;
    setBusy(true);
    setError(null);
    try {
      const saved = await api<ElectionDay>(`/election-days/${day.id}/elections`, {
        method: "POST",
        json: {
          type: choice,
          date: day.date,
          request_id: requestIdOnce(requestId, setRequestId),
          ...(name.trim() ? { name: name.trim() } : {}),
          ...(limited.length ? { states: limited } : {}),
        },
      });
      onClose(saved);
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }
  const shown = preview?.key === previewKey ? preview : null;

  return (
    <Modal open={open} title="Add an election" onClose={() => onClose(null)} busy={busy}>
      <form onSubmit={save} noValidate className="flex flex-col gap-3">
        <p className="m-0 text-[14px] text-ink-secondary">
          The type decides the areas, from the national areas held. You can leave an area out afterwards.
        </p>
        <fieldset className="m-0 flex flex-col gap-1 border-0 p-0">
          <legend className={`${LABEL} mb-1`}>Type</legend>
          {missing.map((t) => (
            <label key={t.key} className="flex min-h-11 cursor-pointer items-start gap-3 rounded-lg px-2 py-2 hover:bg-surface-sunken">
              <input type="radio" name={`${id}-type`} checked={choice === t.key} onChange={() => setChoice(t.key)}
                className="mt-0.5 size-5 flex-none accent-brand" />
              <span className="flex flex-col">
                <span className="text-[15px] font-bold">{t.label}</span>
                <span className="text-[13px] text-ink-muted">{t.areas}</span>
              </span>
            </label>
          ))}
          {missing.length === 0 ? <p className="m-0 text-[14px] text-ink-muted">This day has every type already.</p> : null}
        </fieldset>
        <Field id={`${id}-name`} label="Name (optional)" value={name} onChange={(e) => setName(e.target.value)}
          placeholder={choice ? `${ELECTION_TYPES.find((t) => t.key === choice)?.label} ${day.date.slice(0, 4)}` : ""}
          hint={`Held on the day's date. ${day.is_test ? "Its name starts with TEST." : ""}`} />
        {allowStates ? (
          <Field id={`${id}-states`} label={allowStates === "any" ? "Limit to states (test election)" : "Only these states"}
            value={states} onChange={(e) => setStates(e.target.value)} placeholder="Plateau"
            hint={allowStates === "any"
              ? "Names or codes, separated by commas. Empty: every area of the type."
              : "Names or codes, separated by commas. Every other state's areas are left out, with the reason. Empty: all states."} />
        ) : null}
        {choice ? (
          <div className="flex flex-col gap-2">
            <Button variant="secondary" onClick={() => void check()} className="self-start">Check what it covers</Button>
            {shown?.p ? <p role="status" className="m-0 text-[14px]">{previewText(shown.p, AREA_NOUN_PLURAL[choice])}</p> : null}
            {shown?.error ? <Notice tone="warning">{shown.error}</Notice> : null}
          </div>
        ) : null}
        {error ? <Notice tone="error">{error}</Notice> : null}
        <div className="flex flex-wrap-reverse justify-end gap-3">
          <Button variant="secondary" onClick={() => onClose(null)} disabled={busy}>Cancel</Button>
          <Button type="submit" disabled={busy || !choice}>{busy ? "Adding…" : "Add election"}</Button>
        </div>
      </form>
    </Modal>
  );
}

/** The election's tracked parties (the rest are "All other parties") and INEC's seat count. */
export function TrackedDialog({
  day,
  election,
  open,
  onClose,
}: {
  day: ElectionDay;
  election: DayElection;
  open: boolean;
  onClose: (saved: ElectionDay | null) => void;
}) {
  const id = useId();
  const [codes, setCodes] = useState<string[]>(election.tracked);
  const [seats, setSeats] = useState(election.seats_official?.toString() ?? "");
  const [seen, setSeen] = useState<string | null>(null);
  const key = open ? election.id : null;
  if (key !== seen) {
    setSeen(key);
    setCodes(election.tracked);
    setSeats(election.seats_official?.toString() ?? "");
  }
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const national = election.type === "presidential";
  const seatsProblem = !national && seats && !/^\d{1,4}$/.test(seats) ? "The seat count is a whole number." : null;

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (seatsProblem) return;
    setBusy(true);
    setError(null);
    try {
      let saved = await api<ElectionDay>(`/elections/${election.id}/tracked`, { method: "PUT", json: { codes } });
      if (!national && (seats ? Number(seats) : null) !== election.seats_official) {
        saved = await api<ElectionDay>(`/elections/${election.id}/seats`, {
          method: "PUT", json: { seats_official: seats ? Number(seats) : null },
        });
      }
      onClose(saved);
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open={open} title={`${election.type_label}: parties and seats`} onClose={() => onClose(null)} busy={busy} wide>
      <form onSubmit={save} noValidate className="flex flex-col gap-4">
        <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
          <legend className={`${LABEL} mb-1`}>
            Tracked parties ({codes.length}): captured one by one; the rest are one “All other parties” figure
          </legend>
          <div className="grid grid-cols-2 gap-x-4 sm:grid-cols-3">
            {day.parties.map((p) => (
              <label key={p.code} className="flex min-h-11 cursor-pointer items-center gap-2.5 text-[14px]">
                <input type="checkbox" checked={codes.includes(p.code)} className="size-5 flex-none accent-brand"
                  onChange={(e) => setCodes((c) => (e.target.checked ? [...c, p.code] : c.filter((x) => x !== p.code)))} />
                <span className="font-mono font-bold">{p.code}</span>
                <span className="truncate text-ink-muted" title={p.name}>{p.name}</span>
              </label>
            ))}
          </div>
        </fieldset>
        {!national ? (
          <Field id={`${id}-seats`} label={`INEC's seat count (${election.areas_set_up.toLocaleString("en-US")} set up)`}
            mono inputMode="numeric" value={seats} onChange={(e) => setSeats(e.target.value.trim())} />
        ) : null}
        {seatsProblem ? <Notice tone="warning">{seatsProblem}</Notice> : null}
        {error ? <Notice tone="error">{error}</Notice> : null}
        <Actions busy={busy} onCancel={() => onClose(null)} submit="Save" />
      </form>
    </Modal>
  );
}
