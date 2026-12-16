"use client";

import { useId, useState, type ReactNode } from "react";
import { Chip, SMALL } from "@/components/inec";
import { Mono, Panel } from "@/components/results";
import { Field, Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import { formatDateTimeLagos } from "@/lib/format/datetime";
import { formatCount } from "@/lib/format/number";
import { fetcherState, type FetcherHealth } from "@/lib/inec/inec";
import { usePolled } from "@/lib/results/use-summary";

/** The IReV fetcher's health for staff; admins also set which IReV election to fetch. */
export function FetcherPanel({ electionId, isAdmin }: { electionId: string; isAdmin: boolean }) {
  const polled = usePolled<FetcherHealth>(`/inec/fetcher?election=${electionId}`, undefined, 30_000);
  const [saved, setSaved] = useState<{ h: FetcherHealth; at: number } | null>(null);
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const id = useId();

  // A save shows at once, until a newer poll arrives.
  const h = saved && (polled.loadedAt ?? 0) < saved.at ? saved.h : polled.data;
  if (!h) return polled.error ? <Notice tone="warning">Could not load the IReV fetcher: {polled.error}</Notice> : null;
  // Judged at the last load (every 30 s), so the render stays pure.
  const state = fetcherState(h, Math.max(polled.loadedAt ?? 0, saved?.at ?? 0));

  async function pause(paused: boolean) {
    setBusy(true);
    setError(null);
    try {
      const out = await api<FetcherHealth>(`/elections/${electionId}/irev-pause`, { method: "PUT", json: { paused } });
      setSaved({ h: out, at: Date.now() });
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not save. Try again.");
    } finally {
      setBusy(false);
    }
  }

  async function save(irevId: string | null) {
    setBusy(true);
    setError(null);
    try {
      const out = await api<FetcherHealth>(`/elections/${electionId}/irev-source`, {
        method: "PUT",
        json: { irev_election_id: irevId, enabled: irevId !== null },
      });
      setSaved({ h: out, at: Date.now() });
      setEditing(false);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not save. Try again.");
    } finally {
      setBusy(false);
    }
  }

  const blockPaused = h.paused_until && Date.parse(h.paused_until) > (polled.loadedAt ?? 0);
  const rows: Array<{ k: string; v: ReactNode }> = [
    {
      k: "Admin pause",
      v: h.paused_by_admin ? (
        <span>
          On since {formatDateTimeLagos(h.admin_paused_at)}
          {h.admin_paused_by ? ` by ${h.admin_paused_by}` : ""}
          {h.admin_pause_note ? `: ${h.admin_pause_note}` : ""}
        </span>
      ) : (
        "Off"
      ),
    },
    {
      k: "IReV's own pause",
      v: blockPaused ? (
        <span>
          Until {formatDateTimeLagos(h.paused_until)}: {h.pause_reason ?? "no reason given"}
        </span>
      ) : (
        "None"
      ),
    },
    {
      k: "Watch states",
      v: (
        <span>
          {h.watch_states.map((s) => s.name).join(", ") || "None"}: <Mono>{formatCount(h.watch_wards_fresh)}</Mono> of{" "}
          <Mono>{formatCount(h.watch_wards)}</Mono> wards read in the last {2 * h.fetch_every_minutes} min
        </span>
      ),
    },
    {
      k: "Rest of the country",
      v: (
        <span>
          <Mono>{formatCount(h.other_wards_fresh)}</Mono> of <Mono>{formatCount(h.other_wards)}</Mono> wards read in the last{" "}
          {h.slow_pass_minutes} min
        </span>
      ),
    },
    { k: "Posted by INEC", v: <span><Mono>{formatCount(h.pus_posted)}</Mono> polling units (images fetched for watch states and units with an agent result)</span> },
    { k: "Last successful fetch", v: formatDateTimeLagos(h.last_success_at) },
    { k: "Wards checked", v: <Mono>{formatCount(h.wards_checked)}</Mono> },
    {
      k: "Published by INEC",
      v: (
        <span>
          <Mono>{formatCount(h.pus_published)}</Mono> of <Mono>{formatCount(h.pus_with_result)}</Mono> polling units with an
          agent result
        </span>
      ),
    },
  ];
  if (h.last_error) rows.push({ k: "Last error", v: <span>{h.last_error} · {formatDateTimeLagos(h.last_error_at)}</span> });

  return (
    <Panel label="IReV fetcher" className="flex flex-col gap-3 px-[18px] py-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="m-0 text-[17px] font-extrabold">IReV fetcher</h2>
        <Chip tone={state.tone}>{state.label}</Chip>
      </div>
      <p className="m-0 text-[13px] leading-snug text-ink-muted">{state.text}</p>
      {h.mapped ? (
        <p className="m-0 text-[13px] text-ink-muted">
          IReV election <Mono className="text-ink">{h.irev_election_id}</Mono>
          {h.irev_election_name ? <> · {h.irev_election_name}</> : null}
        </p>
      ) : null}
      {h.mapped ? (
        <dl className="m-0 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1.5 text-[13px]">
          {rows.map((r) => (
            <div key={r.k} className="contents">
              <dt className="font-bold text-ink-muted">{r.k}</dt>
              <dd className="m-0 break-words">{r.v}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      {isAdmin && !editing ? (
        <div className="flex flex-wrap gap-2">
          <button type="button" className={SMALL} onClick={() => { setValue(h.irev_election_id ?? ""); setEditing(true); }}>
            {h.mapped ? "Change IReV election" : "Set IReV election"}
          </button>
          {h.mapped && h.enabled ? (
            <button type="button" className={SMALL} disabled={busy} onClick={() => pause(!h.paused_by_admin)}>
              {h.paused_by_admin ? "Resume fetching" : "Pause fetching"}
            </button>
          ) : null}
          {h.mapped && h.enabled ? (
            <button type="button" className={SMALL} disabled={busy} onClick={() => save(null)}>
              Turn off
            </button>
          ) : null}
        </div>
      ) : null}
      {isAdmin && editing ? (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void save(value.trim());
          }}
        >
          <Field
            id={`${id}-irev`}
            label="IReV election id"
            mono
            value={value}
            maxLength={24}
            autoComplete="off"
            spellCheck={false}
            onChange={(e) => setValue(e.target.value)}
            hint="The 24 letters and digits after /elections/ in the IReV address for this election. Check it on IReV; it is never guessed."
          />
          <div className="flex flex-wrap gap-2">
            <button type="submit" className={SMALL} disabled={busy || value.trim().length !== 24}>
              Save and turn on
            </button>
            <button type="button" className={SMALL} disabled={busy} onClick={() => setEditing(false)}>
              Cancel
            </button>
          </div>
        </form>
      ) : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
      <p className="m-0 text-xs text-ink-muted">
        Forms fetched from INEC&apos;s public IReV portal and read by the system. Never official results.
      </p>
    </Panel>
  );
}
