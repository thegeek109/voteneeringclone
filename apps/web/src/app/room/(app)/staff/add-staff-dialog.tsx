"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Button, Field, Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import type { Area } from "@/lib/api/types";
import {
  EMPTY_NEW_STAFF,
  newStaffBody,
  newStaffProblem,
  STAFF_ROLE_HINT,
  STAFF_ROLE_LABEL,
  type CreatedStaff,
  type ExecAreaLevel,
  type NewStaff,
  RACE_AREA,
  RACE_AREA_LEVELS,
  type StaffRole,
} from "@/lib/staff/staff";
import type { StaffElection } from "@/lib/results/elections";
import { TemporaryPassword } from "./temporary-password";

interface StateArea {
  id: string;
  code: string;
  name: string;
}

const EXEC_LEVELS: Array<{ id: ExecAreaLevel; label: string }> = [
  { id: "state", label: "A whole state" },
  { id: "senatorial_district", label: "A Senate district" },
  { id: "federal_constituency", label: "A federal constituency" },
  { id: "state_constituency", label: "A state constituency" },
  { id: "lga", label: "One LGA" },
  { id: "ward", label: "One ward" },
];

const SELECT =
  "min-h-11 w-full min-w-0 rounded-xl border-[1.5px] border-line bg-surface px-3 text-[15px] font-semibold text-ink";

/**
 * Add an account. The system makes a temporary password, shown once after
 * the account is created; the person sets their own at the first sign-in.
 */
export function AddStaffDialog({
  open,
  roles,
  onClose,
}: {
  open: boolean;
  /** The roles this admin may add (super admins: all; admins: coordinators). */
  roles: StaffRole[];
  onClose: (changed: boolean) => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  const [form, setForm] = useState<NewStaff>(EMPTY_NEW_STAFF);
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<CreatedStaff | null>(null);
  const [lgas, setLgas] = useState<Area[] | null>(null);
  // The wards of one LGA (the list for another LGA is never shown).
  const [loadedWards, setLoadedWards] = useState<{ lgaId: string; list: Area[] } | null>(null);

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) {
      setForm({ ...EMPTY_NEW_STAFF, role: roles.length === 1 ? roles[0] : "" });
      setTried(false);
      setBusy(false);
      setError(null);
      setCreated(null);
      d.showModal();
    } else if (!open && d.open) d.close();
  }, [open, roles]);

  const coordinator = form.role === "coordinator";
  // Executives: everything, or one election plus one area (spec 8.24).
  const execOne = form.role === "executive" && form.execScope === "one";
  const raceLevel = execOne && RACE_AREA_LEVELS.includes(form.execLevel);
  const needsLgas = coordinator || (execOne && form.execLevel !== "state" && !raceLevel);
  const needsWard = coordinator ? form.areaLevel === "ward" : execOne && form.execLevel === "ward";
  const [elections, setElections] = useState<StaffElection[] | null>(null);
  const [states, setStates] = useState<StateArea[] | null>(null);
  useEffect(() => {
    if (!open || !execOne || elections) return;
    api<StaffElection[]>("/elections")
      .then((list) => setElections(list.filter((e) => !(e as StaffElection & { archived?: boolean }).archived)))
      .catch((e) => setError(e instanceof ApiError ? e.message : String(e)));
  }, [open, execOne, elections]);
  useEffect(() => {
    if (!open || !execOne || (form.execLevel !== "state" && !raceLevel) || states) return;
    api<StateArea[]>("/states")
      .then(setStates)
      .catch((e) => setError(e instanceof ApiError ? e.message : String(e)));
  }, [open, execOne, form.execLevel, raceLevel, states]);
  // A race's own areas, for the chosen state (e.g. Plateau's 3 Senate districts).
  const [raceAreas, setRaceAreas] = useState<{ key: string; list: StateArea[] } | null>(null);
  const raceKey = raceLevel && form.stateId ? `${form.execLevel}:${form.stateId}` : "";
  useEffect(() => {
    if (!open || !raceKey || raceAreas?.key === raceKey) return;
    const path = `${RACE_AREA[form.execLevel].path}?state=${encodeURIComponent(form.stateId)}`;
    api<StateArea[]>(path)
      .then((list) => setRaceAreas({ key: raceKey, list }))
      .catch((e) => setError(e instanceof ApiError ? e.message : String(e)));
  }, [open, raceKey, raceAreas, form.execLevel, form.stateId]);
  const raceList = raceAreas?.key === raceKey ? raceAreas.list : null;

  useEffect(() => {
    if (!open || !needsLgas || lgas) return;
    api<Area[]>("/lgas")
      .then(setLgas)
      .catch((e) => setError(e instanceof ApiError ? e.message : String(e)));
  }, [open, needsLgas, lgas]);

  useEffect(() => {
    const lgaId = form.lgaId;
    if (!lgaId || !needsWard) return;
    let stale = false;
    api<Area[]>(`/lgas/${lgaId}/wards`)
      .then((list) => {
        if (!stale) setLoadedWards({ lgaId, list });
      })
      .catch((e) => {
        if (!stale) setError(e instanceof ApiError ? e.message : String(e));
      });
    return () => {
      stale = true;
    };
  }, [form.lgaId, needsWard]);

  const wards = loadedWards?.lgaId === form.lgaId ? loadedWards.list : null;
  const set = <K extends keyof NewStaff>(key: K, value: NewStaff[K]) => setForm((f) => ({ ...f, [key]: value }));
  const problem = newStaffProblem(form);

  function close() {
    const changed = created !== null;
    setCreated(null); // forget the password
    onClose(changed);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setTried(true);
    if (problem) return;
    setBusy(true);
    setError(null);
    try {
      setCreated(await api<CreatedStaff>("/users", { method: "POST", json: newStaffBody(form) }));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <dialog
      ref={ref}
      aria-labelledby={`${id}-title`}
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) close();
      }}
      className="m-auto max-h-[calc(100dvh-32px)] w-[min(560px,calc(100vw-32px))] rounded-2xl border border-line bg-surface p-0 text-ink backdrop:bg-black/50"
    >
      {open && created ? (
        <div className="flex flex-col gap-4 p-6">
          <div className="flex flex-col gap-1">
            <h2 id={`${id}-title`} className="m-0 text-xl font-extrabold">Account added</h2>
            <p className="m-0 text-[15px] font-bold">{created.full_name}</p>
            <p className="m-0 break-all text-[13px] text-ink-muted">
              {created.email} · {STAFF_ROLE_LABEL[created.role]}
              {created.area ? ` · ${created.area}` : ""}
            </p>
          </div>
          <TemporaryPassword password={created.temporary_password} />
          <div className="flex justify-end">
            <Button onClick={close}>Done</Button>
          </div>
        </div>
      ) : open ? (
        <form onSubmit={submit} noValidate className="flex flex-col gap-4 p-6">
          <h2 id={`${id}-title`} className="m-0 text-xl font-extrabold">Add an account</h2>
          <Field id={`${id}-name`} label="Full name" autoComplete="off" value={form.full_name}
            onChange={(e) => set("full_name", e.target.value)} />
          <Field id={`${id}-email`} label="Email" type="email" autoComplete="off" value={form.email}
            hint="They sign in with this." onChange={(e) => set("email", e.target.value)} />
          <Field id={`${id}-phone`} label="Phone (optional)" type="tel" inputMode="tel" autoComplete="off" mono
            value={form.phone} onChange={(e) => set("phone", e.target.value)} />

          <fieldset className="m-0 flex flex-col gap-1 border-0 p-0">
            <legend className="mb-1 text-[13px] font-bold text-ink-muted">Role</legend>
            {roles.map((r) => (
              <label key={r} className="flex min-h-11 cursor-pointer items-start gap-3 rounded-lg px-2 py-2 hover:bg-surface-sunken">
                <input type="radio" name={`${id}-role`} value={r} checked={form.role === r}
                  onChange={() => set("role", r)} className="mt-0.5 size-5 flex-none accent-brand" />
                <span className="flex flex-col">
                  <span className="text-[15px] font-bold">{STAFF_ROLE_LABEL[r]}</span>
                  <span className="text-[13px] text-ink-muted">{STAFF_ROLE_HINT[r]}</span>
                </span>
              </label>
            ))}
          </fieldset>

          {coordinator ? (
            <div className="flex flex-col gap-3 rounded-xl border border-line-soft bg-surface-sunken p-3">
              <div className="flex flex-col gap-1.5">
                <label htmlFor={`${id}-lga`} className="text-[13px] font-bold text-ink-muted">LGA</label>
                <select id={`${id}-lga`} className={SELECT} value={form.lgaId}
                  onChange={(e) => setForm((f) => ({ ...f, lgaId: e.target.value, wardId: "" }))}>
                  <option value="">{lgas ? "Choose an LGA" : "Loading…"}</option>
                  {lgas?.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
                </select>
              </div>
              <fieldset className="m-0 flex flex-wrap gap-x-5 border-0 p-0">
                <legend className="mb-1 text-[13px] font-bold text-ink-muted">Area</legend>
                {(["lga", "ward"] as const).map((level) => (
                  <label key={level} className="flex min-h-11 cursor-pointer items-center gap-2 text-[15px]">
                    <input type="radio" name={`${id}-level`} checked={form.areaLevel === level}
                      onChange={() => setForm((f) => ({ ...f, areaLevel: level, wardId: "" }))}
                      className="size-5 accent-brand" />
                    {level === "lga" ? "The whole LGA" : "One ward"}
                  </label>
                ))}
              </fieldset>
              {form.areaLevel === "ward" ? (
                <div className="flex flex-col gap-1.5">
                  <label htmlFor={`${id}-ward`} className="text-[13px] font-bold text-ink-muted">Ward</label>
                  <select id={`${id}-ward`} className={SELECT} value={form.wardId} disabled={!form.lgaId}
                    onChange={(e) => set("wardId", e.target.value)}>
                    <option value="">{!form.lgaId ? "Choose the LGA first" : wards ? "Choose a ward" : "Loading…"}</option>
                    {wards?.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
                  </select>
                </div>
              ) : null}
            </div>
          ) : null}

          {form.role === "executive" ? (
            <div className="flex flex-col gap-3 rounded-xl border border-line-soft bg-surface-sunken p-3">
              <fieldset className="m-0 flex flex-col border-0 p-0">
                <legend className="mb-1 text-[13px] font-bold text-ink-muted">What they see</legend>
                {([["all", "Everything: all elections and areas"], ["one", "One election and one area"]] as const).map(([v, label]) => (
                  <label key={v} className="flex min-h-11 cursor-pointer items-center gap-2 text-[15px]">
                    <input type="radio" name={`${id}-exec`} checked={form.execScope === v}
                      onChange={() => set("execScope", v)} className="size-5 accent-brand" />
                    {label}
                  </label>
                ))}
              </fieldset>
              {execOne ? (
                <>
                  <div className="flex flex-col gap-1.5">
                    <label htmlFor={`${id}-election`} className="text-[13px] font-bold text-ink-muted">Election</label>
                    <select id={`${id}-election`} className={SELECT} value={form.execElectionId}
                      onChange={(e) => set("execElectionId", e.target.value)}>
                      <option value="">{elections ? "Choose an election" : "Loading…"}</option>
                      {elections?.map((e) => <option key={e.id} value={e.id}>{e.is_test ? `TEST · ${e.label}` : e.label}</option>)}
                    </select>
                  </div>
                  <fieldset className="m-0 flex flex-wrap gap-x-5 border-0 p-0">
                    <legend className="mb-1 text-[13px] font-bold text-ink-muted">Area</legend>
                    {EXEC_LEVELS.map((l) => (
                      <label key={l.id} className="flex min-h-11 cursor-pointer items-center gap-2 text-[15px]">
                        <input type="radio" name={`${id}-exec-level`} checked={form.execLevel === l.id}
                          onChange={() => setForm((f) => ({ ...f, execLevel: l.id, wardId: "", raceAreaId: "" }))}
                          className="size-5 accent-brand" />
                        {l.label}
                      </label>
                    ))}
                  </fieldset>
                  {form.execLevel === "state" || raceLevel ? (
                    <div className="flex flex-col gap-1.5">
                      <label htmlFor={`${id}-state`} className="text-[13px] font-bold text-ink-muted">State</label>
                      <select id={`${id}-state`} className={SELECT} value={form.stateId}
                        onChange={(e) => setForm((f) => ({ ...f, stateId: e.target.value, raceAreaId: "" }))}>
                        <option value="">{states ? "Choose a state" : "Loading…"}</option>
                        {states?.map((st) => <option key={st.id} value={st.id}>{st.name}</option>)}
                      </select>
                    </div>
                  ) : (

                    <div className="flex flex-col gap-1.5">
                      <label htmlFor={`${id}-exec-lga`} className="text-[13px] font-bold text-ink-muted">LGA</label>
                      <select id={`${id}-exec-lga`} className={SELECT} value={form.lgaId}
                        onChange={(e) => setForm((f) => ({ ...f, lgaId: e.target.value, wardId: "" }))}>
                        <option value="">{lgas ? "Choose an LGA" : "Loading…"}</option>
                        {lgas?.map((l) => <option key={l.id} value={l.id}>{l.state_name ? `${l.name}, ${l.state_name}` : l.name}</option>)}
                      </select>
                    </div>
                  )}
                  {raceLevel ? (
                    <div className="flex flex-col gap-1.5">
                      <label htmlFor={`${id}-race-area`} className="text-[13px] font-bold text-ink-muted">
                        {RACE_AREA[form.execLevel].noun[0].toUpperCase() + RACE_AREA[form.execLevel].noun.slice(1)}
                      </label>
                      <select id={`${id}-race-area`} className={SELECT} value={form.raceAreaId} disabled={!form.stateId}
                        onChange={(e) => set("raceAreaId", e.target.value)}>
                        <option value="">{!form.stateId ? "Choose the state first" : raceList ? "Choose one" : "Loading…"}</option>
                        {raceList?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
                      </select>
                    </div>
                  ) : null}
                  {form.execLevel === "ward" ? (
                    <div className="flex flex-col gap-1.5">
                      <label htmlFor={`${id}-exec-ward`} className="text-[13px] font-bold text-ink-muted">Ward</label>
                      <select id={`${id}-exec-ward`} className={SELECT} value={form.wardId} disabled={!form.lgaId}
                        onChange={(e) => set("wardId", e.target.value)}>
                        <option value="">{!form.lgaId ? "Choose the LGA first" : wards ? "Choose a ward" : "Loading…"}</option>
                        {wards?.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
                      </select>
                    </div>
                  ) : null}
                </>
              ) : null}
              <p className="m-0 text-[13px] text-ink-muted">
                Read only. They see the lead in their races from approved results, the count, the INEC comparison
                and incidents; never agent names, phone numbers or PINs. Everything: every race in the state and the
                leadership page.
              </p>
            </div>
          ) : null}

          <p className="m-0 text-[13px] text-ink-muted">
            The system makes a temporary password and shows it once. At their first sign-in they choose their own
            password, then set up an authenticator app.
          </p>
          {tried && problem ? <Notice tone="warning">{problem}</Notice> : null}
          {error ? <Notice tone="error">{error}</Notice> : null}
          <div className="flex flex-wrap justify-end gap-3">
            <Button variant="secondary" onClick={close} disabled={busy}>Cancel</Button>
            <Button type="submit" disabled={busy}>{busy ? "Adding…" : "Add account"}</Button>
          </div>
        </form>
      ) : null}
    </dialog>
  );
}
