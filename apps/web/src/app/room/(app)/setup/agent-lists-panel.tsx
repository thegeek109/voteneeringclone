"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useId, useRef, useState } from "react";
import { errorText } from "@/components/agent-rows";
import { SELECT } from "@/components/election-picker";
import { PuCode, WithPuCodes } from "@/components/pu-code";
import { Mono, Panel } from "@/components/results";
import { Badge, Button, Field, Notice } from "@/components/ui";
import {
  AREA_LABEL,
  CONFLICT_TEXT,
  areaLevels,
  canConfirm,
  isWorking,
  outcomeText,
  progressPercent,
  reviewStep,
  noAgentText,
  reviewTiles,
  templateHref,
  tickedInOrder,
  type AgentListUpload,
  type AreaLevel,
  type Choice,
  type Conflict,
  type ConflictType,
  type Problem,
} from "@/lib/agents/agent-lists";
import { downloadHref } from "@/lib/agents/coverage";
import { api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { areaName } from "@/lib/format/area";
import { formatCount } from "@/lib/format/number";
import { PU_CODE_HINT, PU_CODE_PATTERN } from "@/lib/format/pu-code";
import type { ResultsDay, Tab } from "@/lib/results/national";
import { FileButton } from "./import-report";
import { PinSlipsPanel } from "./pin-slips";
import { SmsSummary } from "@/components/sms-status";
import { useMe } from "../room-session";

interface AreaChoice {
  id: string;
  name: string;
  state_name: string;
  state_id: string;
}

interface Paged<T> {
  total: number;
  items: T[];
}

interface Uncovered {
  total: number;
  state: { id: string; code: string; name: string; polling_units: number };
  lgas: Array<{
    id: string;
    code: string;
    name: string;
    count: number;
    wards: Array<{ id: string; code: string; name: string; polling_units: Array<{ code: string; name: string }> }>;
  }>;
}

const LINK_BUTTON =
  "inline-flex min-h-11 items-center rounded-[10px] border-[1.5px] border-line bg-surface px-4 text-[15px] font-bold text-ink";

/** Setup > Agent lists: lists per election (one or more of a day's) and area, and who is still missing. */
export function AgentListsPanel({ onChanged }: { onChanged: () => void }) {
  const me = useMe();
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const [days, setDays] = useState<ResultsDay[] | null>(null);
  const [areas, setAreas] = useState<{ key: string; list: AreaChoice[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [slips, setSlips] = useState(false);
  const [adding, setAdding] = useState(false);
  const listId = params.get("list");
  const daySel = useId();
  const areaSel = useId();

  useEffect(() => {
    api<ResultsDay[]>("/results/days").then(
      (all) => setDays(all.filter((d) => d.id !== null && d.elections.length > 0)),
      (e) => setError(errorText(e)),
    );
  }, []);

  const day = days ? (days.find((d) => d.id === params.get("day")) ?? days.find((d) => d.is_current) ?? days[0] ?? null) : null;
  const tickedIds = new Set((params.get("elections") ?? "").split(",").filter(Boolean));
  const ticked = day ? tickedInOrder(day.elections, tickedIds) : [];
  const levels = areaLevels(ticked);
  const asked = params.get("level") as AreaLevel | null;
  const level: AreaLevel | null = asked && levels.includes(asked) ? asked : (levels[0] ?? null);
  const areasKey = day && ticked.length && level ? `${day.id}|${ticked.map((e) => e.id).join(",")}|${level}` : "";
  const areaList = areas && areas.key === areasKey ? areas.list : null;
  const area = areaList?.find((a) => a.id === params.get("area")) ?? null;

  const setParam = (changes: Record<string, string | null>) => {
    const q = new URLSearchParams(params.toString());
    q.set("tab", "agents");
    for (const [k, v] of Object.entries(changes)) {
      if (v === null) q.delete(k);
      else q.set(k, v);
    }
    router.replace(`${pathname}?${q}`);
  };
  const toggle = (e: Tab) => {
    const next = new Set(tickedIds);
    if (next.has(e.id)) next.delete(e.id);
    else next.add(e.id);
    setParam({ elections: [...next].join(",") || null, area: null, level: null, list: null });
  };

  useEffect(() => {
    if (!areasKey) return;
    let stale = false;
    const [d, es, lv] = areasKey.split("|");
    api<AreaChoice[]>(`/agent-lists/areas?${new URLSearchParams({ day: d, elections: es, level: lv })}`).then(
      (list) => !stale && setAreas({ key: areasKey, list }),
      (e) => !stale && setError(errorText(e)),
    );
    return () => {
      stale = true;
    };
  }, [areasKey]);

  const chosenText = ticked.map((e) => e.type_label).join(", ");

  return (
    <div className="flex flex-col gap-6">
      <Panel label="Import agents" className="flex flex-col gap-4 p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex flex-col gap-1">
            <h2 className="m-0 text-lg font-extrabold">Import agents</h2>
            <p className="m-0 max-w-[760px] text-[14px] text-ink-secondary">
              Lists are per election. Tick one or more of the day&apos;s elections, then the area: a state, or for the
              Senate, House of Reps or State House of Assembly alone, its senatorial district or constituency. Name, phone
              and PU code (notes optional; an &quot;elections&quot; column can give a row only some of the ticked
              elections). A polling unit can have a different agent for each election, or one person for several; one
              person has one account and one PIN. You review every change before anything is saved.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" onClick={() => setSlips((v) => !v)}>
              {slips ? "Close PIN slips" : "Print PIN slips"}
            </Button>
            <Button variant="secondary" onClick={() => setAdding((v) => !v)}>
              {adding ? "Close" : "Add one agent"}
            </Button>
          </div>
        </div>
        <SmsSummary superAdmin={me.role === "super_admin"} />
        {slips ? (
          <PinSlipsPanel
            dayId={day?.id ?? null}
            dayLabel={day ? `${day.is_test ? "TEST: " : ""}${day.label}` : null}
            onClose={() => setSlips(false)}
            onIssued={onChanged}
          />
        ) : null}
        {adding && day ? (
          <AddAgentForm
            elections={ticked.length ? ticked : day.elections.slice(0, 1)}
            onAdded={() => {
              setAdding(false);
              onChanged();
            }}
          />
        ) : null}
        {error ? <Notice tone="error">{error}</Notice> : null}
        {days && days.length === 0 ? <Notice tone="info">There is no election day in use yet.</Notice> : null}
        {day && days ? (
          <div className="flex flex-col gap-4">
            <div className="flex min-w-0 flex-col gap-1.5 md:max-w-[560px]">
              <label htmlFor={daySel} className="text-[13px] font-bold text-ink-secondary">Election day</label>
              <select
                id={daySel}
                value={day.id ?? ""}
                onChange={(e) => setParam({ day: e.target.value, elections: null, level: null, area: null, list: null })}
                className={SELECT}
              >
                {days.map((d) => (
                  <option key={d.id} value={d.id ?? ""}>{d.label}</option>
                ))}
              </select>
            </div>
            <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
              <legend className="mb-1.5 text-[13px] font-bold text-ink-secondary">Elections on this list</legend>
              <div className="flex flex-wrap gap-2">
                {day.elections.map((e) => {
                  const on = tickedIds.has(e.id);
                  return (
                    <label
                      key={e.id}
                      className={cn(
                        "inline-flex min-h-11 cursor-pointer items-center gap-2.5 rounded-xl border-[1.5px] px-3.5 text-[15px] font-semibold",
                        on ? "border-brand bg-surface-sunken text-ink" : "border-line bg-surface text-ink",
                      )}
                    >
                      <input type="checkbox" checked={on} onChange={() => toggle(e)} className="size-5 accent-brand" />
                      {e.type_label}
                    </label>
                  );
                })}
              </div>
            </fieldset>
            {levels.length > 1 ? (
              <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
                <legend className="mb-1.5 text-[13px] font-bold text-ink-secondary">Area</legend>
                <div role="radiogroup" className="flex flex-wrap gap-2">
                  {levels.map((lv) => (
                    <label
                      key={lv}
                      className={cn(
                        "inline-flex min-h-11 cursor-pointer items-center gap-2.5 rounded-xl border-[1.5px] px-3.5 text-[15px] font-semibold",
                        level === lv ? "border-brand bg-surface-sunken" : "border-line bg-surface",
                      )}
                    >
                      <input
                        type="radio"
                        name="area-level"
                        checked={level === lv}
                        onChange={() => setParam({ level: lv, area: null, list: null })}
                        className="size-5 accent-brand"
                      />
                      {AREA_LABEL[lv]}
                    </label>
                  ))}
                </div>
              </fieldset>
            ) : null}
            {level ? (
              <div className="flex flex-wrap items-end gap-3">
                <div className="flex min-w-0 flex-[1_1_320px] flex-col gap-1.5 md:flex-none">
                  <label htmlFor={areaSel} className="text-[13px] font-bold text-ink-secondary">{AREA_LABEL[level]}</label>
                  <select
                    id={areaSel}
                    value={area?.id ?? ""}
                    onChange={(e) => setParam({ area: e.target.value || null, list: null })}
                    className={SELECT}
                    disabled={!areaList}
                  >
                    <option value="">{areaList ? `Choose a ${AREA_LABEL[level].toLowerCase()}` : "Loading…"}</option>
                    {(areaList ?? []).map((a) => (
                      <option key={a.id} value={a.id}>
                        {areaName(a.name)}
                        {level === "state" ? "" : ` (${areaName(a.state_name)})`}
                      </option>
                    ))}
                  </select>
                </div>
                {area && day.id ? (
                  <a href={templateHref(day.id, ticked.map((e) => e.id), level, area.id)} download className={LINK_BUTTON}>
                    Download template
                  </a>
                ) : null}
              </div>
            ) : (
              <p className="m-0 text-[14px] text-ink-muted">Tick at least one election.</p>
            )}
          </div>
        ) : null}
        {day?.id && level && area && !listId ? (
          <UploadForm
            dayId={day.id}
            electionIds={ticked.map((e) => e.id)}
            level={level}
            areaId={area.id}
            summary={`${chosenText} · ${areaName(area.name)}${level === "state" ? "" : ` ${AREA_LABEL[level].toLowerCase()}`}`}
            onStarted={(id) => setParam({ list: id })}
          />
        ) : null}
        {day && ticked.length && level && !area ? (
          <p className="m-0 text-[14px] text-ink-muted">
            Choose the {AREA_LABEL[level].toLowerCase()}. The template lists every polling unit there that votes in the
            ticked elections, with its agent for each: fill it in and upload it back.
          </p>
        ) : null}
      </Panel>

      {listId ? <Review id={listId} onDone={onChanged} onClose={() => setParam({ list: null })} /> : null}

      {area && ticked.length ? (
        <CoverageList elections={ticked} stateId={area.state_id} stateName={area.state_name} />
      ) : null}
    </div>
  );
}

function UploadForm({
  dayId,
  electionIds,
  level,
  areaId,
  summary,
  onStarted,
}: {
  dayId: string;
  electionIds: string[];
  level: AreaLevel;
  areaId: string;
  summary: string;
  onStarted: (id: string) => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function send() {
    if (!file) return;
    setBusy(true);
    setError(null);
    const form = new FormData();
    form.append("file", file);
    form.append("election_day_id", dayId);
    form.append("election_ids", electionIds.join(","));
    form.append("area_level", level);
    form.append("area_id", areaId);
    try {
      const up = await api<AgentListUpload>("/agent-lists", { method: "POST", body: form });
      onStarted(up.id);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col gap-3 rounded-xl border border-line-soft bg-surface-sunken p-4">
      <p className="m-0 text-[14px] font-semibold">{summary}</p>
      <div className="flex flex-wrap items-center gap-3">
        <FileButton
          accept=".xlsx,.csv,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
          onFile={setFile}
          label={file ? `File: ${file.name}` : "Choose the file"}
        />
        <Button disabled={!file || busy} onClick={() => void send()}>
          {busy ? "Uploading…" : "Upload and review"}
        </Button>
      </div>
      <p className="m-0 text-[13px] text-ink-muted">
        Up to 10 MB. Large lists (13,000 rows and more) are read in the background with a progress bar; you can leave
        the page and come back. The review is kept for 24 hours.
      </p>
      {error ? <Notice tone="error">{error}</Notice> : null}
    </div>
  );
}

function ProgressBar({ u }: { u: AgentListUpload }) {
  const pct = progressPercent(u);
  return (
    <div className="flex flex-col gap-2" role="status" aria-live="polite">
      <div className="flex flex-wrap items-baseline justify-between gap-2 text-[14px]">
        <span className="font-semibold">{reviewStep(u).text}</span>
        {u.progress_total > 0 ? (
          <Mono className="text-ink-secondary">
            {formatCount(u.progress_done)} of {formatCount(u.progress_total)} rows
          </Mono>
        ) : null}
      </div>
      <span
        role="progressbar"
        aria-label="Progress"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct ?? undefined}
        className="block h-2.5 w-full overflow-hidden rounded-full bg-line"
      >
        <span
          className={cn("block h-full bg-brand transition-[width]", pct === null && "w-1/4 animate-pulse")}
          style={pct === null ? undefined : { width: `${pct}%` }}
        />
      </span>
    </div>
  );
}

function Review({ id, onDone, onClose }: { id: string; onDone: () => void; onClose: () => void }) {
  const [u, setU] = useState<AgentListUpload | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [busy, setBusy] = useState(false);
  // The status the last answer had: Confirm finishing (confirming -> confirmed) refreshes the counts.
  const lastStatus = useRef<string | null>(null);

  useEffect(() => {
    let stale = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const load = () =>
      api<AgentListUpload>(`/agent-lists/${id}`).then(
        (got) => {
          if (stale) return;
          if (got.status === "confirmed" && lastStatus.current === "confirming") onDone();
          lastStatus.current = got.status;
          setU(got);
          setError(null);
          if (isWorking(got)) timer = setTimeout(load, 1000);
        },
        (e) => !stale && setError(errorText(e)),
      );
    void load();
    return () => {
      stale = true;
      if (timer) clearTimeout(timer);
    };
  }, [id, tick, onDone]);


  async function act(path: string, init: RequestInit & { json?: unknown } = { method: "POST" }) {
    setBusy(true);
    setError(null);
    try {
      const got = await api<AgentListUpload>(`/agent-lists/${id}${path}`, init);
      lastStatus.current = got.status;
      setU(got);
      setTick((n) => n + 1);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  if (!u) return error ? <Notice tone="error">{error}</Notice> : <p className="m-0 text-ink-muted">Loading the review…</p>;
  const step = reviewStep(u, formatCount);
  return (
    <Panel label="Review the list" className="flex flex-col gap-4 p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex flex-col gap-1">
          <h2 className="m-0 text-lg font-extrabold">Review: {u.area_label}</h2>
          <p className="m-0 text-[14px] text-ink-secondary">
            {u.elections.map((e) => e.short_label).join(", ")} · {u.election_day_label} ·{" "}
            <span className="font-mono">{u.filename}</span>
          </p>
        </div>
        <Button variant="secondary" onClick={onClose}>
          {u.status === "ready" ? "Back (keep for later)" : "Close"}
        </Button>
      </div>

      {isWorking(u) ? <ProgressBar u={u} /> : null}
      {u.status === "failed" ? <Notice tone="error"><strong>The file could not be read.</strong> {step.text}</Notice> : null}
      {u.status === "abandoned" ? <Notice tone="info">{step.text}</Notice> : null}
      {u.status === "confirmed" && u.outcome ? (
        <Notice tone="ok"><strong>Saved.</strong> {outcomeText(u.outcome, formatCount)}</Notice>
      ) : null}

      {u.counts ? (
        <ul aria-label="What the file holds" className="m-0 grid list-none grid-cols-2 gap-3 p-0 md:grid-cols-4">
          {reviewTiles(u.counts).map((t) => (
            <li key={t.key} className="flex min-w-0 flex-col gap-1 rounded-2xl border border-line bg-surface px-4 py-3.5">
              <span className="text-[13px] font-bold text-ink-secondary">{t.label}</span>
              <Mono className={cn("text-[26px] leading-tight", t.tone === "warning" && "text-st-flag-fg", t.tone === "danger" && "text-alert-fg")}>
                {formatCount(t.value)}
              </Mono>
              <span className="text-[13px] text-ink-muted">
                {t.key === "new"
                  ? `${formatCount(u.counts!.new_people)} new people · ${formatCount(u.counts!.assignments)} election assignments in all`
                  : t.key === "unchanged"
                    ? "already on the list"
                    : t.key === "conflicts"
                      ? "need your choice"
                      : "rows left out"}
              </span>
            </li>
          ))}
        </ul>
      ) : null}

      {u.counts && noAgentText(u.counts, formatCount) ? (
        <p className="m-0 text-[14px] text-ink-secondary">{noAgentText(u.counts, formatCount)}</p>
      ) : null}

      {u.counts && u.counts.conflicts > 0 ? <Conflicts u={u} busy={busy} act={act} /> : null}
      {u.counts && u.counts.problems > 0 ? <Problems u={u} /> : null}

      {u.status === "ready" ? (
        <div className="flex flex-col gap-3 border-t border-line pt-4">
          <p className={cn("m-0 text-[14px]", step.key === "decide" ? "font-semibold text-st-flag-fg" : "text-ink-secondary")}>
            {step.text}
          </p>
          <div className="flex flex-wrap gap-3">
            <Button disabled={busy || !canConfirm(u)} onClick={() => void act("/confirm")}>
              Confirm and save
            </Button>
            <Button
              variant="secondary"
              disabled={busy}
              onClick={() => {
                if (window.confirm("Abandon this list? Nothing from it is saved.")) void act("/abandon");
              }}
            >
              Abandon
            </Button>
          </div>
        </div>
      ) : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
    </Panel>
  );
}

const TYPES: ConflictType[] = ["pu_taken", "phone_elsewhere", "name_differs"];

function Conflicts({
  u,
  busy,
  act,
}: {
  u: AgentListUpload;
  busy: boolean;
  act: (path: string, init: RequestInit & { json?: unknown }) => Promise<void>;
}) {
  const [items, setItems] = useState<Conflict[] | null>(null);
  const [total, setTotal] = useState(0);
  const [limit, setLimit] = useState(100);
  useEffect(() => {
    let stale = false;
    api<Paged<Conflict>>(`/agent-lists/${u.id}/conflicts?limit=${limit}`).then((p) => {
      if (stale) return;
      setItems(p.items);
      setTotal(p.total);
    });
    return () => {
      stale = true;
    };
  }, [u.id, u.decided, limit]);
  const ready = u.status === "ready";
  const decide = (json: unknown) => act("/decisions", { method: "PUT", json });
  return (
    <section aria-label="Conflicts" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 className="m-0 text-base font-extrabold">
          Conflicts <Mono className="text-ink-muted">· {formatCount(u.counts!.conflicts)} rows</Mono>
          {ready ? (
            <span className="ml-2 text-[13px] font-semibold text-ink-secondary">
              {formatCount(u.decided)} decided, {formatCount(u.undecided)} to go
            </span>
          ) : null}
        </h3>
        {ready ? (
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" disabled={busy} onClick={() => void decide({ all: "replace" })}>
              Replace all
            </Button>
            <Button variant="secondary" disabled={busy} onClick={() => void decide({ all: "cancel" })}>
              Cancel all
            </Button>
          </div>
        ) : null}
      </div>
      <p className="m-0 text-[13px] text-ink-muted">
        Each conflict names its election. The same person on another day&apos;s list, or for another election at the same
        polling unit, is not a conflict. Nothing is deleted: a replaced agent only loses that election at that polling
        unit.
      </p>
      {TYPES.filter((t) => u.counts![t] > 0).map((t) => (
        <div key={t} className="flex flex-col gap-2">
          <h4 className="m-0 text-[14px] font-bold">
            {CONFLICT_TEXT[t].title} <Mono className="text-ink-muted">· {formatCount(u.counts![t])}</Mono>
          </h4>
          <p className="m-0 text-[13px] text-ink-muted">{CONFLICT_TEXT[t].help}</p>
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {(items ?? []).filter((c) => c.type === t).map((c) => (
              <li key={c.id} className="grid gap-3 rounded-xl border border-line bg-surface px-4 py-3 md:grid-cols-[8.5rem_minmax(0,1fr)_minmax(0,1fr)_19rem] md:items-center">
                <span className="flex flex-col gap-0.5">
                  <span className="text-[12px] font-bold uppercase tracking-[0.4px] text-ink-muted">Election</span>
                  <span className="text-[14px] font-bold">{c.elections}</span>
                </span>
                <span className="flex flex-col gap-0.5">
                  <span className="text-[12px] font-bold uppercase tracking-[0.4px] text-ink-muted">Now</span>
                  <span className="text-[14px]"><WithPuCodes text={c.now} /></span>
                </span>
                <span className="flex flex-col gap-0.5">
                  <span className="text-[12px] font-bold uppercase tracking-[0.4px] text-ink-muted">In your file · row {c.line}</span>
                  <span className="text-[14px] font-semibold"><WithPuCodes text={c.in_file} /></span>
                </span>
                {c.note ? (
                  <p className="m-0 text-[13px] text-ink-secondary md:col-span-4 md:-mt-1 md:order-last">
                    <WithPuCodes text={c.note} />
                  </p>
                ) : null}
                <span className="flex flex-wrap items-center gap-2 md:justify-end">
                  {ready ? (
                    (["replace", "cancel"] as Choice[]).map((choice) => (
                      <button
                        key={choice}
                        type="button"
                        aria-pressed={c.choice === choice}
                        disabled={busy}
                        onClick={() => void decide({ decisions: { [c.id]: choice } })}
                        className={cn(
                          "min-h-11 rounded-[10px] px-3.5 text-sm font-bold",
                          c.choice === choice ? "border-2 border-ink bg-ink text-canvas" : "border-[1.5px] border-line bg-surface text-ink",
                        )}
                      >
                        {CONFLICT_TEXT[t][choice]}
                      </button>
                    ))
                  ) : (
                    <Badge tone="none">{c.choice ? CONFLICT_TEXT[t][c.choice] : "Not decided"}</Badge>
                  )}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ))}
      {items && total > items.length ? (
        <Button variant="secondary" onClick={() => setLimit((n) => n + 400)}>
          Show more conflicts ({formatCount(total - items.length)} more)
        </Button>
      ) : null}
    </section>
  );
}

function Problems({ u }: { u: AgentListUpload }) {
  const [page, setPage] = useState<Paged<Problem> | null>(null);
  useEffect(() => {
    api<Paged<Problem>>(`/agent-lists/${u.id}/problems?limit=100`).then(setPage, () => undefined);
  }, [u.id]);
  return (
    <section aria-label="Problems" className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 className="m-0 text-base font-extrabold">
          Problems <Mono className="text-ink-muted">· {formatCount(u.counts!.problems)} rows left out</Mono>
        </h3>
        <a
          href={`/api/v1/agent-lists/${u.id}/problems.csv`}
          download
          className="inline-flex min-h-11 items-center rounded-[10px] border-[1.5px] border-line bg-surface px-4 text-[15px] font-bold text-ink"
        >
          Download problems (CSV)
        </a>
      </div>
      <div className="overflow-x-auto rounded-xl border border-line">
        <table className="w-full min-w-[560px] border-collapse text-sm">
          <thead>
            <tr className="bg-surface-sunken text-left text-xs uppercase tracking-[0.4px] text-ink-muted">
              <th scope="col" className="border-b border-line px-3 py-3 font-bold">Row</th>
              <th scope="col" className="border-b border-line px-3 py-3 font-bold">Name</th>
              <th scope="col" className="border-b border-line px-3 py-3 font-bold">Phone</th>
              <th scope="col" className="border-b border-line px-3 py-3 font-bold">PU code</th>
              <th scope="col" className="border-b border-line px-3 py-3 font-bold">Problem</th>
            </tr>
          </thead>
          <tbody>
            {(page?.items ?? []).map((p) => (
              <tr key={p.line} className="border-t border-line-soft">
                <td className="px-3 py-2.5 font-mono">{formatCount(p.line)}</td>
                <td className="px-3 py-2.5">{p.name || "(blank)"}</td>
                <td className="px-3 py-2.5 font-mono">{p.phone_last4 || "(blank)"}</td>
                <td className="whitespace-nowrap px-3 py-2.5 font-mono font-semibold">{p.pu_code || "(blank)"}</td>
                <td className="px-3 py-2.5 font-semibold text-st-flag-fg">{p.problem}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {page && page.total > page.items.length ? (
        <p className="m-0 text-[13px] text-ink-muted">
          Showing the first {formatCount(page.items.length)}; the CSV has all {formatCount(page.total)}.
        </p>
      ) : null}
    </section>
  );
}

/** The state's polling units with no agent for an election, by LGA and ward (one election at a time). */
function CoverageList({ elections, stateId, stateName }: { elections: Tab[]; stateId: string; stateName: string }) {
  const [pick, setPick] = useState<string | null>(null);
  const election = elections.find((e) => e.id === pick) ?? elections[0];
  const [got, setGot] = useState<{ key: string; data: Uncovered } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const key = `${election.id}/${stateId}`;
  useEffect(() => {
    let stale = false;
    const [e, s] = key.split("/");
    api<Uncovered>(`/agent-coverage/uncovered?election=${e}&state=${s}`).then(
      (d) => !stale && setGot({ key: `${e}/${s}`, data: d }),
      (err) => !stale && setError(errorText(err)),
    );
    return () => {
      stale = true;
    };
  }, [key]);
  const data = got && got.key === key ? got.data : null;
  return (
    <Panel label="Polling units with no agent" className="flex flex-col gap-3 p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex flex-col gap-1">
          <h2 className="m-0 text-lg font-extrabold">
            Polling units with no {election.type_label} agent: {areaName(stateName)}
          </h2>
          {data ? (
            <p className="m-0 text-[14px] text-ink-secondary">
              <Mono>{formatCount(data.total)}</Mono> of <Mono>{formatCount(data.state.polling_units)}</Mono> polling
              units that vote in this election have no agent for it.
            </p>
          ) : null}
        </div>
        <a href={downloadHref(election.id, [`state:${stateId}`], "uncovered")} download className={LINK_BUTTON}>
          Download (CSV)
        </a>
      </div>
      {elections.length > 1 ? (
        <div role="group" aria-label="Election" className="flex flex-wrap gap-2">
          {elections.map((e) => (
            <button
              key={e.id}
              type="button"
              aria-pressed={e.id === election.id}
              onClick={() => setPick(e.id)}
              className={cn(
                "min-h-11 rounded-full px-3.5 text-sm font-semibold",
                e.id === election.id ? "border-2 border-ink bg-ink text-canvas" : "border-[1.5px] border-line bg-surface text-ink",
              )}
            >
              {e.type_label}
            </button>
          ))}
        </div>
      ) : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
      {data && data.total === 0 ? (
        <Notice tone="ok">Every polling unit in {areaName(stateName)} has a {election.type_label} agent.</Notice>
      ) : null}
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {(data?.lgas ?? []).map((lga) => (
          <li key={lga.id}>
            <details className="rounded-xl border border-line bg-surface">
              <summary className="flex min-h-11 cursor-pointer items-center justify-between gap-3 px-4 py-2 font-bold">
                <span>{areaName(lga.name)}</span>
                <Badge tone="warning">{formatCount(lga.count)} without an agent</Badge>
              </summary>
              <div className="flex flex-col gap-3 border-t border-line-soft px-4 py-3">
                {lga.wards.map((w) => (
                  <div key={w.id} className="flex flex-col gap-1">
                    <h3 className="m-0 text-[14px] font-bold">
                      {areaName(w.name)} <Mono className="text-ink-muted">· {formatCount(w.polling_units.length)}</Mono>
                    </h3>
                    <ul className="m-0 grid list-none grid-cols-1 gap-x-4 gap-y-0.5 p-0 text-[13px] sm:grid-cols-2">
                      {w.polling_units.map((p) => (
                        <li key={p.code}>
                          <PuCode code={p.code} /> <span className="text-ink-muted">{p.name}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
              </div>
            </details>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

function AddAgentForm({ elections, onAdded }: { elections: Tab[]; onAdded: () => void }) {
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await api("/agents", {
        method: "POST",
        json: { full_name: name, phone, pu_code: code.trim() || null, election_ids: elections.map((e) => e.id) },
      });
      onAdded();
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-4 rounded-xl border border-line bg-surface-sunken p-4">
      <div className="flex flex-wrap gap-4">
        <div className="flex-[1_1_220px]">
          <Field id="new-name" label="Full name" required value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="flex-[1_1_180px]">
          <Field id="new-phone" label="Phone number" mono type="tel" required value={phone} onChange={(e) => setPhone(e.target.value)} />
        </div>
        <div className="flex-[1_1_180px]">
          <Field
            id="new-pu"
            label="Polling unit code (optional)"
            mono
            placeholder="31-12-02-006"
            pattern={PU_CODE_PATTERN}
            title={PU_CODE_HINT}
            value={code}
            onChange={(e) => setCode(e.target.value)}
          />
        </div>
      </div>
      {error ? <Notice tone="error">{error}</Notice> : null}
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" disabled={busy}>
          Add agent
        </Button>
        <span className="text-[13px] text-ink-muted">
          With a polling unit, they go on the list of {elections.map((e) => e.type_label).join(", ")}. Generate a PIN for
          them on the Agents screen.
        </span>
      </div>
    </form>
  );
}
