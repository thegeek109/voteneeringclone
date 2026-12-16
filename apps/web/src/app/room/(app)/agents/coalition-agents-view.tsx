"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useId, useState } from "react";
import { CopyNumber } from "@/components/agent-call";
import { SELECT, useElectionDays } from "@/components/election-picker";
import { Chip } from "@/components/inec";
import { DemoBanner, LoadState, Mono, Panel } from "@/components/results";
import { Button, Field, Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import type { Agent } from "@/lib/api/types";
import { telHref } from "@/lib/calls/calls";
import { cn } from "@/lib/cn";
import {
  AGENT_TYPES,
  agentTone,
  areaCodeProblem,
  coalitionAgentsPath,
  NOUN,
  type AgentType,
  type CoalitionAgent,
  type CoalitionAgents,
  type CollationLevel,
} from "@/lib/collation/collation";
import { areaName } from "@/lib/format/area";
import { formatCount } from "@/lib/format/number";
import { formatPhone } from "@/lib/format/phone";
import { dayOptionLabel } from "@/lib/results/national";
import { usePolled } from "@/lib/results/use-summary";
import { useMe } from "../room-session";
import { PinDialog } from "../setup/pin-dialog";

const TH = "whitespace-nowrap px-3 py-3 text-left text-xs font-bold uppercase tracking-[0.4px] text-ink-muted border-b border-line";
const TD = "px-3 py-2.5 border-t border-line-soft align-top";
const LINK = "font-bold text-brand underline-offset-2 hover:underline";

/** The Agents screen's three types. Polling unit is the default and its view is unchanged. */
export function AgentTypeTabs({ current }: { current: AgentType }) {
  return (
    <nav aria-label="Agent type" className="px-4 pt-5 md:px-8">
      <ul className="m-0 flex list-none flex-wrap gap-x-6 gap-y-1 border-b border-line p-0">
        {AGENT_TYPES.map((t) => {
          const on = t.id === current;
          return (
            <li key={t.id}>
              <Link
                href={t.id === "polling_unit" ? "/room/agents" : `/room/agents?type=${t.id}`}
                aria-current={on ? "page" : undefined}
                className={cn(
                  "-mb-px inline-flex min-h-11 items-center whitespace-nowrap border-b-[3px] px-0.5 text-base no-underline",
                  on ? "border-sr-head font-extrabold text-sr-head" : "border-transparent font-semibold text-ink-muted",
                )}
              >
                {t.label}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

/**
 * Ward or local government coalition agents for an election day, in the
 * reader's scope: counts, each agent's area and status in words, and (admins)
 * add one and issue their PIN.
 */
export function CoalitionAgentsView({ level }: { level: CollationLevel }) {
  const me = useMe();
  const isAdmin = me.role === "admin" || me.role === "super_admin";
  const params = useSearchParams();
  const router = useRouter();
  const dayParam = params.get("day");
  const picker = useElectionDays(null);
  const days = (picker.days ?? []).filter((d) => d.id !== null);
  const [query, setQuery] = useState(params.get("q") ?? "");
  const [page, setPage] = useState(1);
  const [version, setVersion] = useState(0);
  const path = coalitionAgentsPath(level, dayParam, params.get("q") ?? "", page);
  const list = usePolled<CoalitionAgents>(`${path}${path.includes("?") ? "&" : "?"}v=${version}`);
  const data = list.data && list.data.level === level ? list.data : null;
  const dayId = useId();
  const [pinFor, setPinFor] = useState<Agent | null>(null);
  const [one, many] = NOUN[level];
  const href = (patch: Record<string, string | null>) => {
    const q = new URLSearchParams(params.toString());
    for (const [k, v] of Object.entries(patch)) {
      if (v) q.set(k, v);
      else q.delete(k);
    }
    return `/room/agents?${q.toString()}`;
  };

  return (
    <>
      <DemoBanner />
      <main id="main-content" className="flex flex-1 flex-col gap-5 px-4 pb-10 pt-6 md:px-8">
        <div className="flex flex-wrap items-end gap-3">
          <div className="flex min-w-0 flex-[1_1_320px] flex-col gap-1.5 md:flex-none">
            <label htmlFor={dayId} className="text-[13px] font-bold text-ink-secondary">Election day</label>
            <select
              id={dayId}
              value={data?.election_day_id ?? dayParam ?? ""}
              onChange={(e) => {
                setPage(1);
                router.push(href({ day: e.target.value }));
              }}
              className={SELECT}
            >
              {days.map((d) => (
                <option key={d.id!} value={d.id!}>{dayOptionLabel(d)}</option>
              ))}
            </select>
          </div>
          <form
            role="search"
            className="flex min-w-0 flex-[1_1_320px] items-end gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              setPage(1);
              router.push(href({ q: query.trim() || null }));
            }}
          >
            <Field
              id="coalition-find"
              label={`Find a ${one} agent`}
              placeholder="Name, last 4 digits of the phone, or place"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              className="min-w-0"
            />
            <Button type="submit" variant="secondary">Find</Button>
          </form>
        </div>

        <header className="flex flex-col gap-1">
          <h1 className="m-0 font-display text-[30px] leading-tight tracking-[-0.6px] md:text-[38px]">
            {level === "ward" ? "Ward coalition agents" : "Local government coalition agents"}
          </h1>
          <p className="m-0 text-[15px] text-ink-secondary">
            Each holds one {one} for the day and sends its collation sheet ({level === "ward" ? "EC8B" : "EC8C"}) for every
            election of the day with a {one} level.
          </p>
        </header>

        <LoadState loading={!data} error={list.error}>
          {data ? (
            <>
              <ul aria-label="Summary" className="m-0 grid list-none grid-cols-2 gap-3 p-0 lg:grid-cols-4">
                {[
                  { label: "Agents", value: data.counts.agents, note: `${one} coalition agents on this day` },
                  { label: "PIN issued", value: data.counts.pin_issued, note: `of ${formatCount(data.counts.agents)}` },
                  { label: "Signed in", value: data.counts.signed_in, note: `of ${formatCount(data.counts.agents)}` },
                  { label: "All sheets sent", value: data.counts.all_sent, note: `${formatCount(data.counts.none_sent)} have sent none` },
                ].map((t) => (
                  <li key={t.label} className="flex min-w-0 flex-col gap-1 rounded-2xl border border-line bg-surface px-4 py-3.5">
                    <span className="text-[13px] font-bold text-ink-secondary">{t.label}</span>
                    <Mono className="text-[26px] leading-tight">{formatCount(t.value)}</Mono>
                    <span className="text-[13px] text-ink-muted">{t.note}</span>
                  </li>
                ))}
              </ul>

              {isAdmin ? <AddCoalitionAgent level={level} dayId={data.election_day_id} onAdded={() => setVersion((v) => v + 1)} /> : null}

              {data.items.length === 0 ? (
                <Notice tone="info">
                  No {one} coalition agents {params.get("q") ? "match this search" : "on this day in your area yet"}.
                </Notice>
              ) : (
                <Panel label={`${many} coalition agents`} className="overflow-hidden">
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[720px] border-collapse text-[14px]">
                      <thead>
                        <tr>
                          <th scope="col" className={TH}>Agent</th>
                          <th scope="col" className={TH}>{level === "ward" ? "Ward" : "Local government"}</th>
                          <th scope="col" className={TH}>Status</th>
                          <th scope="col" className={cn(TH, "text-right")}>Sheets sent</th>
                          {isAdmin ? <th scope="col" className={TH}><span className="sr-only">Actions</span></th> : null}
                        </tr>
                      </thead>
                      <tbody>
                        {data.items.map((a) => (
                          <Row key={a.agent_id} a={a} level={level} isAdmin={isAdmin} onPin={() => setPinFor(asAgent(a))} />
                        ))}
                      </tbody>
                    </table>
                  </div>
                </Panel>
              )}
              {data.total > data.page_size ? (
                <div className="flex items-center gap-3">
                  <Button variant="secondary" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Previous</Button>
                  <span className="text-[14px] text-ink-secondary">
                    Page {page} of {Math.ceil(data.total / data.page_size)}
                  </span>
                  <Button variant="secondary" disabled={page * data.page_size >= data.total} onClick={() => setPage((p) => p + 1)}>
                    Next
                  </Button>
                </div>
              ) : null}
            </>
          ) : null}
        </LoadState>
        <p className="m-0 border-t border-line pt-4 text-[13px] text-ink-muted">
          Their sheets are on {level === "ward" ? "Ward results" : "Local government results"}. Every figure there is
          agent-reported, not an official INEC result.
        </p>
      </main>
      {isAdmin ? (
        <PinDialog
          agent={pinFor}
          onClose={(issued) => {
            setPinFor(null);
            if (issued) setVersion((v) => v + 1);
          }}
        />
      ) : null}
    </>
  );
}

function Row({ a, level, isAdmin, onPin }: { a: CoalitionAgent; level: CollationLevel; isAdmin: boolean; onPin: () => void }) {
  return (
    <tr>
      <td className={TD}>
        <div className="flex flex-col gap-0.5">
          <span className="font-bold">{a.name}</span>
          {a.phone ? (
            <span className="flex flex-wrap items-center gap-x-3">
              <a href={telHref(a.phone)} className={cn(LINK, "inline-flex min-h-11 items-center whitespace-nowrap")}>
                {formatPhone(a.phone)}
              </a>
              <CopyNumber phone={a.phone} />
            </span>
          ) : null}
        </div>
      </td>
      <td className={TD}>
        <div className="flex flex-col gap-0.5">
          <span className="font-semibold">
            {areaName(a.area_name)} <Mono className="whitespace-nowrap text-ink-muted">{a.area_code}</Mono>
          </span>
          <span className="text-[13px] text-ink-muted">
            {level === "ward" ? `${areaName(a.lga_name)} LGA · ` : ""}
            {areaName(a.state_name)}
          </span>
        </div>
      </td>
      <td className={TD}>
        <Chip tone={agentTone(a.status)}>{a.status_label}</Chip>
      </td>
      <td className={cn(TD, "text-right font-mono")}>
        {a.sent} of {a.elections}
      </td>
      {isAdmin ? (
        <td className={TD}>
          <Button variant="secondary" onClick={onPin}>{a.pin_issued ? "New PIN" : "Issue PIN"}</Button>
        </td>
      ) : null}
    </tr>
  );
}

/** The PIN dialog takes an agent; a coalition agent has no polling unit. */
function asAgent(a: CoalitionAgent): Agent {
  return {
    id: a.agent_id, full_name: a.name, phone: a.phone, is_active: true, has_pin: a.pin_issued, pin_set_at: null,
    locked: false, locked_until: null, last_login_at: null, assignment: null,
  } as unknown as Agent;
}

function AddCoalitionAgent({ level, dayId, onAdded }: { level: CollationLevel; dayId: string; onAdded: () => void }) {
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [replace, setReplace] = useState(false);
  const one = NOUN[level][0];

  async function add(withReplace: boolean) {
    const problem = areaCodeProblem(level, code);
    if (!name.trim() || !phone.trim()) return setMessage({ tone: "error", text: "Enter the agent's name and phone." });
    if (problem) return setMessage({ tone: "error", text: problem });
    setBusy(true);
    setMessage(null);
    try {
      const out = await api<{ area: { code: string; name: string } }>("/coalition-agents", {
        method: "POST",
        json: { full_name: name, phone, agent_type: level, area_code: code.trim(), election_day_id: dayId, replace: withReplace },
      });
      setMessage({ tone: "ok", text: `Added ${name.trim()} for ${areaName(out.area.name)} (${out.area.code}). Issue their PIN next.` });
      setName("");
      setPhone("");
      setCode("");
      setReplace(false);
      onAdded();
    } catch (e) {
      const text = e instanceof Error ? e.message : String(e);
      setReplace(e instanceof ApiError && e.status === 409 && text.includes("Replace them?"));
      setMessage({ tone: "error", text });
    } finally {
      setBusy(false);
    }
  }

  return (
    <details className="rounded-2xl border border-line bg-surface px-4 py-3">
      <summary className="flex min-h-11 cursor-pointer items-center text-[15px] font-bold">
        Add a {one} coalition agent
      </summary>
      <form
        className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-[1fr_1fr_200px_auto] md:items-end"
        onSubmit={(e) => {
          e.preventDefault();
          void add(false);
        }}
      >
        <Field id={`add-${level}-name`} label="Name" value={name} onChange={(e) => setName(e.target.value)} />
        <Field id={`add-${level}-phone`} label="Phone" inputMode="tel" value={phone} onChange={(e) => setPhone(e.target.value)} />
        <Field
          id={`add-${level}-code`}
          label={level === "ward" ? "Ward code" : "LGA code"}
          placeholder={level === "ward" ? "31-12-02" : "31-12"}
          mono
          value={code}
          onChange={(e) => setCode(e.target.value)}
        />
        <Button type="submit" disabled={busy}>{busy ? "Adding…" : "Add"}</Button>
      </form>
      {message ? (
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <Notice tone={message.tone === "ok" ? "ok" : "error"}>{message.text}</Notice>
          {replace ? (
            <Button variant="secondary" disabled={busy} onClick={() => void add(true)}>
              Replace them
            </Button>
          ) : null}
        </div>
      ) : null}
    </details>
  );
}
