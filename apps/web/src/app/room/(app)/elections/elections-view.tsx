"use client";

import { useEffect, useId, useState } from "react";
import { ElectionTabs } from "@/components/election-tabs";
import { TestBadge, TEST_NOTICE } from "@/components/test-election";
import { Badge, Button, Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import { announceElectionsChanged } from "@/lib/results/elections";
import {
  archiveConfirm,
  dayWindow,
  doubleFormText,
  irevTestConfirm,
  livePublishConfirm,
  pathText,
  type DayElection,
  type DoubleForm,
  type ElectionCounts,
  type ElectionDay,
  type ListedElection,
} from "@/lib/elections/elections";
import { formatElectionDate } from "@/lib/election-day/day";
import { formatCount } from "@/lib/format/number";
import { LIVE_SITE_URL } from "@/lib/config/live";
import { useMe } from "../room-session";
import { AreasPanel } from "./areas-panel";
import { AddElectionDialog, DayDialog, PartiesDialog, TrackedDialog } from "./day-dialogs";
import { DeletedList, DeleteDialog, ElectionCountsPanel, RenameDialog } from "./manage-dialogs";
import { INPUT, LABEL } from "./modal";

function message(e: unknown): string {
  return e instanceof ApiError ? e.message : String(e);
}

type Dialog = "new-day" | "edit-day" | "parties" | "add-election" | "tracked" | "rename" | "delete" | null;

/**
 * Admin > Elections: election days and their elections. Admins and super
 * admins only (the API enforces it). Coordinators and the legal team do not
 * get this screen: it is the room's set-up; they see the current election in
 * the header and on their own screens.
 */
export function ElectionsView() {
  const me = useMe();
  const isAdmin = me.role === "admin" || me.role === "super_admin";
  // Deleting is for super admins only (the API refuses everyone else); hidden for others.
  const isSuper = me.role === "super_admin";
  const [deleting, setDeleting] = useState<{ kind: "election" | "day"; id: string } | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [dayLock, setDayLock] = useState<{ id: string; lock: string | null } | null>(null);
  const id = useId();
  const [days, setDays] = useState<ElectionDay[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [dayId, setDayId] = useState<string | null>(null);
  const [tab, setTab] = useState<string | null>(null);
  const [dialog, setDialog] = useState<Dialog>(null);
  const [version, setVersion] = useState(0);
  const [busy, setBusy] = useState(false);
  const [listed, setListed] = useState<ListedElection[]>([]);
  const [doubles, setDoubles] = useState<DoubleForm[]>([]);

  useEffect(() => {
    if (!isAdmin) return;
    let stale = false;
    Promise.all([
      api<ElectionDay[]>("/election-days"),
      api<ListedElection[]>("/elections"),
      api<DoubleForm[]>("/elections/double-forms"),
    ]).then(
      ([list, all, twice]) => {
        if (stale) return;
        setDays(list);
        setListed(all);
        setDoubles(twice);
        setError(null);
      },
      (e: unknown) => !stale && setError(message(e)),
    );
    return () => {
      stale = true;
    };
  }, [isAdmin, version]);

  if (!isAdmin) {
    return (
      <Notice tone="info">
        Only admins open Elections. It sets up election days, their elections and parties; the current election shows
        in the header.
      </Notice>
    );
  }

  const day =
    days?.find((d) => d.id === dayId) ?? days?.find((d) => d.is_current) ?? days?.find((d) => !d.is_test) ?? days?.[0] ?? null;
  const election: DayElection | null = day?.elections.find((e) => e.id === tab) ?? day?.elections[0] ?? null;
  const reload = () => setVersion((v) => v + 1);
  const lockFor = dayLock?.id === day?.id ? dayLock?.lock ?? null : null;
  const replaced = (saved: ElectionDay | null) => {
    setDialog(null);
    if (saved) {
      setDays((list) => (list ? (list.some((d) => d.id === saved.id) ? list.map((d) => (d.id === saved.id ? saved : d)) : [...list, saved]) : [saved]));
      setDayId(saved.id);
      reload();
    }
  };

  async function makeCurrent() {
    if (!day || !window.confirm(`Make “${day.label}” the current election day? The room's screens default to it.`)) return;
    setBusy(true);
    try {
      replaced(await api<ElectionDay>(`/election-days/${day.id}/current`, { method: "POST" }));
      announceElectionsChanged();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  async function makeElectionCurrent(e: DayElection) {
    if (!window.confirm(`Make “${e.name}” the current election? The room's screens default to it, and its day becomes the current day.`)) return;
    setBusy(true);
    try {
      await api(`/elections/${e.id}/current`, { method: "POST" });
      setError(null);
      announceElectionsChanged();
      reload();
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }

  async function openParties() {
    if (day && day.elections.length) {
      try {
        const c = await api<ElectionCounts>(`/elections/${day.elections[0].id}/counts`);
        setDayLock({ id: day.id, lock: c.party_lock });
      } catch {
        setDayLock({ id: day.id, lock: null });
      }
    } else if (day) {
      setDayLock({ id: day.id, lock: null });
    }
    setDialog("parties");
  }

  /** The deliberate, audited tick: a test election is never fetched from IReV without it. */
  async function setIrevTest(e: DayElection, allowed: boolean) {
    if (!window.confirm(irevTestConfirm(e.name, allowed))) return;
    setBusy(true);
    try {
      await api(`/elections/${e.id}/irev-test-fetch`, { method: "PUT", json: { allowed } });
      setError(null);
      reload();
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }

  /** The public live site's switch (super admins; the API refuses a TEST or archived election). */
  async function setLive(e: DayElection, publish: boolean) {
    if (!window.confirm(livePublishConfirm(e.name, publish))) return;
    setBusy(true);
    try {
      await api(`/elections/${e.id}/live`, { method: "PUT", json: { published: publish } });
      setError(null);
      setDone(publish ? `“${e.name}” is on the live site.` : `“${e.name}” is off the live site.`);
      reload();
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }

  /** Archive or put back (admins; the API refuses the current election and says why). */
  async function setArchived(e: { id: string; name: string }, archive: boolean) {
    if (!window.confirm(archiveConfirm(e.name, archive))) return;
    setBusy(true);
    try {
      await api(`/elections/${e.id}/${archive ? "archive" : "unarchive"}`, { method: "POST" });
      setError(null);
      reload();
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }

  const archiveButton = (e: { id: string; name: string; is_current: boolean; archived?: boolean }) =>
    e.archived ? (
      <Button variant="secondary" onClick={() => void setArchived(e, false)} disabled={busy}>Put back</Button>
    ) : (
      <Button
        variant="secondary"
        onClick={() => void setArchived(e, true)}
        disabled={busy || e.is_current}
        title={e.is_current ? "The current election can't be archived. Make another day current first." : undefined}
      >
        Archive
      </Button>
    );
  const earlier = listed.filter((e) => e.day_id === null);

  const w = day ? dayWindow(day) : null;

  return (
    <>
      <section className="flex flex-wrap items-end gap-3">
        <div className="mr-auto flex flex-col gap-1">
          <span className="text-[13px] font-bold uppercase tracking-[0.6px] text-ink-muted">Admin</span>
          <h1 className="text-[28px] font-extrabold leading-tight tracking-[-1px] md:text-[34px]">Elections</h1>
          <p className="m-0 text-[15px] text-ink-secondary">
            Election days, their elections, areas and parties. Every change is in the audit log.
          </p>
        </div>
        <Button onClick={() => setDialog("new-day")}>New election day</Button>
      </section>

      {error ? <Notice tone="error">{error}</Notice> : null}
      {done ? <Notice tone="ok">{done}</Notice> : null}
      {doubles.length ? (
        <Notice tone="warning">
          <span className="flex flex-col gap-1">
            <strong>Two forms of the same kind for the same polling units.</strong>
            {doubles.map((d) => (
              <span key={`${d.first}-${d.second}`}>{doubleFormText(d)}</span>
            ))}
            <span>Archive the one that should not be used.</span>
          </span>
        </Notice>
      ) : null}
      {!days && !error ? <p className="m-0 text-ink-muted">Loading…</p> : null}
      {days && days.length === 0 ? (
        <Notice tone="info">No election days yet. Create one, or run the seed command for the 2027 days.</Notice>
      ) : null}

      {day && w ? (
        <section aria-label="Election day" className="flex min-w-0 flex-col gap-4 rounded-[14px] border border-line bg-surface p-4 sm:p-5">
          <div className="flex flex-wrap items-end gap-3">
            <div className="flex min-w-0 flex-1 basis-[300px] flex-col gap-1.5">
              <label htmlFor={`${id}-day`} className={LABEL}>Election day</label>
              <select id={`${id}-day`} className={INPUT} value={day.id} onChange={(e) => { setDayId(e.target.value); setTab(null); }}>
                {days!.map((d) => <option key={d.id} value={d.id}>{d.is_test ? `${d.label} (test, not real)` : d.label}</option>)}
              </select>
            </div>
            <span className="flex flex-wrap gap-2">
              <Button variant="secondary" onClick={() => setDialog("edit-day")}>Edit day</Button>
              <Button variant="secondary" onClick={() => void openParties()}>Parties ({day.parties.length})</Button>
              {!day.is_current && !day.is_test ? (
                <Button variant="secondary" onClick={() => void makeCurrent()} disabled={busy}>Make current</Button>
              ) : null}
              {isSuper ? (
                <Button variant="secondary" className="text-alert-fg"
                  onClick={() => { setDeleting({ kind: "day", id: day.id }); setDialog("delete"); }}>
                  Delete day
                </Button>
              ) : null}
            </span>
          </div>

          {day.is_test ? (
            <p role="status" className="m-0 flex flex-wrap items-center gap-2 rounded-xl border border-st-flag-line bg-st-flag-bg px-3 py-2 text-[14px] text-st-flag-fg">
              <TestBadge />
              <strong>Test day.</strong> {TEST_NOTICE} It is never the current day, and only the agents on its own lists
              get its forms.
            </p>
          ) : null}
          <div className="flex flex-wrap items-center gap-2">
            {day.is_test ? <TestBadge /> : null}
            {day.is_current ? <Badge tone="ok">Current day</Badge> : <Badge tone="none">Not current</Badge>}
            {day.is_open_now ? <Badge tone="ok">Open to agents now</Badge> : <Badge tone="none">Closed to agents now</Badge>}
            {day.parties.length === 0 ? <Badge tone="warning">No parties yet</Badge> : null}
          </div>

          <dl className="m-0 grid grid-cols-1 gap-x-6 gap-y-2 text-[14px] sm:grid-cols-3">
            {([["Check-in opens", w.checkIn], ["Late from", w.late], ["Results close", w.close]] as const).map(([k, v]) => (
              <div key={k} className="flex flex-col rounded-xl bg-surface-sunken px-3 py-2">
                <dt className="text-[12px] font-bold uppercase tracking-[0.4px] text-ink-muted">{k}</dt>
                <dd className="m-0 font-mono text-[17px] font-semibold">{v}</dd>
              </div>
            ))}
          </dl>
          <p className="m-0 text-[13px] text-ink-muted">
            Lagos time. Agents check in and see the day&apos;s forms from check-in to results close, across midnight.
          </p>

          {/* One row of tabs that scrolls sideways on a phone; "Add an election" sits after it. */}
          <div className="flex flex-wrap items-center gap-2 border-b border-line pb-3">
          <ElectionTabs tabs={day.elections} selected={election?.id ?? null} onSelect={setTab} />
            {day.types_missing.length ? (
              <Button variant="secondary" onClick={() => setDialog("add-election")}>Add an election</Button>
            ) : null}
          </div>

          {election ? (
            <section role="tabpanel" aria-label={election.type_label} className="flex flex-col gap-4">
              <div className="flex flex-wrap items-start gap-3">
                <div className="flex min-w-0 flex-1 basis-[300px] flex-col gap-1">
                  <h2 className="m-0 flex flex-wrap items-center gap-2 text-xl font-extrabold">
                    {election.is_test ? <TestBadge /> : null}
                    {election.name}
                    {election.is_current ? <Badge tone="ok">Current election</Badge> : null}
                    {election.archived ? <Badge tone="warning">Archived</Badge> : null}
                  </h2>
                  <p className="m-0 text-[13px] text-ink-muted">Results drill: {pathText(election.area_path)}</p>
                  {election.limited_to_states?.length ? (
                    <p className="m-0 text-[13px] font-semibold text-st-flag-fg">
                      Test election limited to {election.limited_to_states.join(", ")}
                    </p>
                  ) : null}
                </div>
                <span className="flex flex-wrap gap-2">
                  <Button variant="secondary" onClick={() => setDialog("rename")}>Rename</Button>
                  <Button variant="secondary" onClick={() => setDialog("tracked")}>Parties and seats</Button>
                  {!election.is_current && !election.is_test && !election.archived ? (
                    <Button variant="secondary" onClick={() => void makeElectionCurrent(election)} disabled={busy}>Make current</Button>
                  ) : null}
                  {archiveButton(election)}
                  {isSuper ? (
                    <Button variant="secondary" className="text-alert-fg"
                      onClick={() => { setDeleting({ kind: "election", id: election.id }); setDialog("delete"); }}>
                      Delete
                    </Button>
                  ) : null}
                </span>
              </div>
              <ElectionCountsPanel election={election} version={version} />
              <dl className="m-0 grid grid-cols-2 gap-2 text-[14px] sm:grid-cols-4">
                {([
                  ["Seats", election.seat_label],
                  [`${election.area_noun_plural[0].toUpperCase()}${election.area_noun_plural.slice(1)} set up`, formatCount(election.areas_set_up)],
                  ["Left out", formatCount(election.areas_left_out)],
                  ["No election on this day", formatCount(election.areas_not_contested)],
                ] as const).map(([k, v]) => (
                  <div key={k} className="flex flex-col rounded-xl border border-line-soft px-3 py-2">
                    <dt className="text-[12px] text-ink-muted">{k}</dt>
                    <dd className="m-0 font-mono text-[16px] font-semibold">{v}</dd>
                  </div>
                ))}
              </dl>
              <p className="m-0 flex flex-wrap items-center gap-1.5 text-[14px]">
                <span className="text-ink-muted">Tracked:</span>
                {election.tracked.map((c) => <span key={c} className="rounded-md bg-surface-sunken px-2 py-0.5 font-mono text-[13px] font-bold">{c}</span>)}
                <span className="text-ink-muted">+ All other parties</span>
                {election.candidates ? <span className="text-ink-muted">· {formatCount(election.candidates)} named candidates</span> : null}
              </p>
              {election.is_test ? (
                <label className="flex min-h-11 cursor-pointer items-start gap-3 rounded-xl border border-line-soft px-3 py-2.5">
                  <input type="checkbox" checked={Boolean(election.irev_test_allowed)} disabled={busy}
                    onChange={(ev) => void setIrevTest(election, ev.target.checked)} className="mt-0.5 size-5 flex-none accent-brand" />
                  <span className="flex flex-col">
                    <span className="text-[15px] font-bold">Fetch from IReV for this test election</span>
                    <span className="text-[13px] text-ink-muted">
                      Off unless you tick it: a test election is never fetched from INEC&apos;s IReV on its own. Ticking
                      or unticking is in the audit log.
                    </span>
                  </span>
                </label>
              ) : null}
              <div className="flex flex-col gap-2 rounded-xl border border-line-soft px-3 py-2.5">
                <p className="m-0 flex flex-wrap items-center gap-2 text-[14px]">
                  <span className="font-bold">Live site:</span>
                  {election.live_published_at ? <Badge tone="ok">Published</Badge> : <Badge tone="none">Not published</Badge>}
                  <span className="text-ink-secondary">{election.live_status}</span>
                  {election.live_link ? (
                    <a href={`${LIVE_SITE_URL}/${election.live_link}`} target="_blank" rel="noopener" className="font-semibold underline">
                      Open it<span className="sr-only"> (new tab)</span>
                    </a>
                  ) : null}
                </p>
                {isSuper && !election.is_test && !election.archived ? (
                  <label className="flex min-h-11 cursor-pointer items-start gap-3">
                    <input type="checkbox" checked={Boolean(election.live_published_at)} disabled={busy}
                      onChange={(ev) => void setLive(election, ev.target.checked)} className="mt-0.5 size-5 flex-none accent-brand" />
                    <span className="flex flex-col">
                      <span className="text-[15px] font-bold">Publish on the live site</span>
                      <span className="text-[13px] text-ink-muted">
                        Off unless you tick it. Only checked party-agent figures and INEC&apos;s fully read figures are shown;
                        unticking takes it off at once. Both are in the audit log.
                      </span>
                    </span>
                  </label>
                ) : null}
              </div>
              <AreasPanel key={election.id} election={election} onChanged={reload} />
            </section>
          ) : (
            <p className="m-0 text-ink-muted">No elections on this day yet. Add one: the type decides its areas.</p>
          )}
        </section>
      ) : null}

      {earlier.length ? (
        <section aria-label="Earlier elections" className="flex min-w-0 flex-col gap-3 rounded-[14px] border border-line bg-surface p-4 sm:p-5">
          <div className="flex flex-col gap-1">
            <h2 className="m-0 text-lg font-extrabold">Earlier elections</h2>
            <p className="m-0 text-[14px] text-ink-secondary">
              Elections set up before election days (rehearsals). Archive them to take them out of the pickers and the
              agents&apos; forms; everything sent for them is kept.
            </p>
          </div>
          <ul className="m-0 flex list-none flex-col p-0">
            {earlier.map((e) => (
              <li key={e.id} className="flex flex-wrap items-center gap-3 border-t border-line-soft py-2.5 first:border-t-0">
                <span className="mr-auto flex min-w-0 flex-col">
                  <span className="font-bold">{e.label}</span>
                  <span className="text-[13px] text-ink-muted">{formatElectionDate(e.date)}</span>
                </span>
                {e.is_current ? <Badge tone="ok">Current election</Badge> : null}
                {e.archived ? <Badge tone="warning">Archived</Badge> : <Badge tone="none">In use</Badge>}
                {archiveButton({ id: e.id, name: e.label, is_current: e.is_current, archived: e.archived })}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {isSuper ? <DeletedList version={version} /> : null}

      <DayDialog day={null} days={days ?? []} open={dialog === "new-day"} onClose={replaced} />
      {isSuper ? (
        <DeleteDialog target={deleting} open={dialog === "delete"} onClose={(t) => {
          setDialog(null);
          if (t) {
            setDone(`Deleted ${t.name}. ${t.files_note} The deletion is recorded below and in the audit log.`);
            if (t.kind === "day") setDayId(null);
            setTab(null);
            reload();
          }
        }} />
      ) : null}
      {day ? (
        <>
          <DayDialog day={day} open={dialog === "edit-day"} onClose={replaced} />
          <PartiesDialog day={day} days={days ?? []} lock={lockFor} open={dialog === "parties"} onClose={replaced} />
          {election ? <RenameDialog election={election} open={dialog === "rename"} onClose={(changed) => { setDialog(null); if (changed) reload(); }} /> : null}
          <AddElectionDialog day={day} open={dialog === "add-election"} onClose={replaced} />
          {election ? <TrackedDialog day={day} election={election} open={dialog === "tracked"} onClose={replaced} /> : null}
        </>
      ) : null}
    </>
  );
}
