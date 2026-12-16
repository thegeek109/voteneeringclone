"use client";

import { useEffect, useId, useState } from "react";
import { FilterChips } from "@/components/inec";
import { Badge, Button, Field, Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import {
  areaStatus,
  candidateText,
  reasonProblem,
  REASON_MAX,
  type AreasPage,
  type DayElection,
  type ElectionArea,
} from "@/lib/elections/elections";
import { formatDateTimeLagos } from "@/lib/format/datetime";
import { formatCount } from "@/lib/format/number";
import { LABEL, Modal } from "./modal";
import { areaName } from "@/lib/format/area";

const PAGE = 50;
type Show = "all" | "in" | "left_out";

function message(e: unknown): string {
  return e instanceof ApiError ? e.message : String(e);
}

/** The election's areas: search, leave one out (with a reason) or put it back. */
export function AreasPanel({ election, onChanged }: { election: DayElection; onChanged: () => void }) {
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [show, setShow] = useState<Show>("all");
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<AreasPage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const [acting, setActing] = useState<{ area: ElectionArea; kind: "leave" | "restore" | "count" } | null>(null);

  useEffect(() => {
    let stale = false;
    const params = new URLSearchParams({ show, limit: String(PAGE), offset: String(offset) });
    if (search) params.set("q", search);
    api<AreasPage>(`/elections/${election.id}/areas?${params}`).then(
      (p) => {
        if (stale) return;
        setPage(p);
        setError(null);
      },
      (e: unknown) => !stale && setError(message(e)),
    );
    return () => {
      stale = true;
    };
  }, [election.id, search, show, offset, version]);

  const counts = {
    all: election.areas,
    in: election.areas_set_up - election.areas_left_out,
    left_out: election.areas_left_out,
  };

  // One area (the presidential election: the whole country): nothing to find or filter.
  const single = election.areas <= 1;

  return (
    <section aria-label={`${election.type_label} areas`} className="flex flex-col gap-3">
      {single ? null : (
      <>
      <form
        role="search"
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          setOffset(0);
          setSearch(query.trim());
        }}
      >
        <div className="min-w-[200px] flex-1">
          <Field id={`find-${election.id}`} label={`Find a ${election.area_noun}`} type="search" value={query}
            onChange={(e) => setQuery(e.target.value)} placeholder="Name" />
        </div>
        <Button type="submit" variant="secondary">Search</Button>
      </form>
      <FilterChips<Show>
        label="Show"
        options={[
          { id: "all", label: "All" },
          { id: "in", label: "In the election" },
          { id: "left_out", label: "Left out" },
        ]}
        value={show}
        counts={counts}
        onPick={(s) => {
          setOffset(0);
          setShow(s);
        }}
      />
      </>
      )}
      {error ? <Notice tone="error">{error}</Notice> : null}
      {!page ? <p className="m-0 text-ink-muted">Loading…</p> : null}
      {page && page.items.length === 0 ? (
        <p className="m-0 rounded-xl border border-line-soft px-4 py-5 text-center text-ink-muted">No {election.area_noun_plural} match.</p>
      ) : null}
      {page && page.items.length > 0 ? (
        <ul className="m-0 list-none divide-y divide-line-soft overflow-hidden rounded-xl border border-line p-0">
          {page.items.map((a) => {
            const st = areaStatus(a);
            return (
              <li key={a.id} className="flex flex-wrap items-start gap-x-4 gap-y-2 px-4 py-3">
                <div className="flex min-w-0 flex-1 basis-[260px] flex-col gap-1">
                  <span className="flex flex-wrap items-center gap-2">
                    <span className="font-bold">{areaName(a.name)}</span>
                    <Badge tone={st.tone}>{st.label}</Badge>
                  </span>
                  {a.no_election ? <span className="text-[13px] text-ink-muted">{a.no_election_reason}</span> : null}
                  {a.left_out ? (
                    <span className="text-[13px] text-ink-secondary">
                      {a.left_out_reason}
                      <span className="text-ink-muted">
                        {" "}· {a.left_out_by ?? "—"}, <span className="font-mono">{formatDateTimeLagos(a.left_out_at)}</span>
                      </span>
                    </span>
                  ) : null}
                  {!a.no_election ? (
                    <span className="text-[13px] text-ink-muted">
                      {candidateText(a.candidate_count) ?? "Candidates: not entered"}
                      {a.candidates.length ? ` · ${a.candidates.map((c) => `${c.name} (${c.party})`).join(", ")}` : ""}
                    </span>
                  ) : null}
                </div>
                {!a.no_election ? (
                  <span className="flex flex-wrap gap-x-4">
                    <button type="button" className="min-h-11 whitespace-nowrap font-bold text-brand"
                      onClick={() => setActing({ area: a, kind: "count" })}>
                      Candidates
                    </button>
                    {election.type === "presidential" ? null : a.left_out ? (
                      <button type="button" className="min-h-11 whitespace-nowrap font-bold text-brand"
                        onClick={() => setActing({ area: a, kind: "restore" })}>
                        Put back
                      </button>
                    ) : (
                      <button type="button" className="min-h-11 whitespace-nowrap font-bold text-alert-fg"
                        onClick={() => setActing({ area: a, kind: "leave" })}>
                        Leave out
                      </button>
                    )}
                  </span>
                ) : null}
              </li>
            );
          })}
        </ul>
      ) : null}
      {page && page.total > PAGE ? (
        <div className="flex flex-wrap items-center gap-3">
          <span className="mr-auto text-[13px] text-ink-muted">
            <span className="font-mono">{formatCount(offset + 1)}–{formatCount(Math.min(offset + PAGE, page.total))}</span> of{" "}
            <span className="font-mono">{formatCount(page.total)}</span>
          </span>
          <Button variant="secondary" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Previous</Button>
          <Button variant="secondary" disabled={offset + PAGE >= page.total} onClick={() => setOffset(offset + PAGE)}>Next</Button>
        </div>
      ) : null}
      <AreaAction
        election={election}
        acting={acting}
        onClose={(changed) => {
          setActing(null);
          if (changed) {
            setVersion((v) => v + 1);
            onChanged();
          }
        }}
      />
    </section>
  );
}

function AreaAction({
  election,
  acting,
  onClose,
}: {
  election: DayElection;
  acting: { area: ElectionArea; kind: "leave" | "restore" | "count" } | null;
  onClose: (changed: boolean) => void;
}) {
  const id = useId();
  const [reason, setReason] = useState("");
  const [count, setCount] = useState("");
  const [seen, setSeen] = useState<string | null>(null);
  const key = acting ? acting.area.id + acting.kind : null;
  if (key !== seen) {
    setSeen(key);
    setReason("");
    setCount(acting?.area.candidate_count?.toString() ?? "");
  }
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!acting) return <Modal open={false} title="" onClose={() => onClose(false)}>{null}</Modal>;
  const { area, kind } = acting;
  const problem = kind === "leave" ? reasonProblem(reason)
    : kind === "count" && count && !/^\d{1,3}$/.test(count) ? "Write a whole number." : null;
  const shown = areaName(area.name);
  const title = kind === "leave" ? `Leave ${shown} out?` : kind === "restore" ? `Put ${shown} back?` : `Candidates in ${shown}`;

  async function go(e: React.FormEvent) {
    e.preventDefault();
    setTried(true);
    if (problem) return;
    setBusy(true);
    setError(null);
    try {
      const base = `/elections/${election.id}/areas/${area.id}`;
      if (kind === "leave") await api(`${base}/leave-out`, { method: "POST", json: { reason: reason.trim() } });
      else if (kind === "restore") await api(`${base}/restore`, { method: "POST" });
      else await api(`${base}/candidate-count`, { method: "PUT", json: { candidate_count: count ? Number(count) : null } });
      setTried(false);
      onClose(true);
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open title={title} onClose={() => onClose(false)} busy={busy}>
      <form onSubmit={go} noValidate className="flex flex-col gap-3">
        {kind === "leave" ? (
          <>
            <p className="m-0 text-[14px] text-ink-secondary">
              Its polling units will not get the {election.type_label} form. Agents there see only their other forms.
              Your name, the reason and the time go in the audit log; you can put it back later.
            </p>
            <label htmlFor={`${id}-reason`} className={LABEL}>Why (required)</label>
            <textarea id={`${id}-reason`} rows={3} maxLength={REASON_MAX + 20} value={reason}
              onChange={(e) => setReason(e.target.value)} placeholder="e.g. INEC postponed the election in this constituency"
              className="min-h-11 w-full rounded-xl border-[1.5px] border-line bg-surface px-3 py-2 text-[15px] text-ink" />
          </>
        ) : kind === "restore" ? (
          <p className="m-0 text-[14px] text-ink-secondary">
            Left out because: “{area.left_out_reason}”. Its polling units will get the {election.type_label} form again.
          </p>
        ) : (
          <Field id={`${id}-count`} label="How many candidates stand here (empty: not known)" mono inputMode="numeric"
            value={count} onChange={(e) => setCount(e.target.value.trim())} />
        )}
        {tried && problem ? <Notice tone="warning">{problem}</Notice> : null}
        {error ? <Notice tone="error">{error}</Notice> : null}
        <div className="flex flex-wrap-reverse justify-end gap-3">
          <Button variant="secondary" onClick={() => onClose(false)} disabled={busy}>Cancel</Button>
          <Button type="submit" disabled={busy}>
            {busy ? "Saving…" : kind === "leave" ? "Leave out" : kind === "restore" ? "Put back" : "Save"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
