"use client";

/**
 * One agent as a table row (laptop) or a card (phone): name, phone with Call
 * and Copy, polling unit, PIN and sign-in, last call, and for admins Move /
 * Generate PIN / Unlock. Used by the Agents screen's ward table and by Find
 * agent. Every assignment change names the election it is for.
 */

import { useState } from "react";
import { CallActions, type CallableAgent } from "@/components/agent-call";
import { OtherNames } from "@/components/other-names";
import { PuCode } from "@/components/pu-code";
import { Badge, Button, Field, Notice } from "@/components/ui";
import { arrivalLines } from "@/lib/agents/arrival";
import { pinStatus } from "@/lib/agents/pins";
import { api, ApiError } from "@/lib/api/client";
import type { Agent, Assignment, Page } from "@/lib/api/types";
import { areaName } from "@/lib/format/area";
import { formatDateTimeLagos } from "@/lib/format/datetime";
import { formatPhone, phoneSearchTerm } from "@/lib/format/phone";
import { PU_CODE_HINT, PU_CODE_PATTERN } from "@/lib/format/pu-code";

export function errorText(e: unknown): string {
  return e instanceof ApiError ? e.message : String(e);
}

export function callable(agent: Agent): CallableAgent {
  const pu = agent.assignment?.polling_unit;
  return {
    id: agent.id, name: agent.full_name, phone: agent.phone, phone_may_be_wrong: agent.phone_may_be_wrong,
    last_call: agent.last_call, where: pu ? `${pu.code} · ${pu.name}` : undefined,
  };
}

function agentState(agent: Agent) {
  const pu = agent.assignment?.polling_unit;
  return !agent.is_active ? (
    <Badge tone="none">Deactivated</Badge>
  ) : pu ? (
    <Badge tone="ok">On the list</Badge>
  ) : (
    <Badge tone="warning">Not on this election&apos;s list</Badge>
  );
}

/** State, PIN and sign-in. */
export function AgentStatus({ agent }: { agent: Agent }) {
  const pin = pinStatus(agent);
  return (
    <span className="flex flex-col items-start gap-1">
      <span className="flex flex-wrap gap-1.5">
        {agentState(agent)}
        <Badge tone={pin.tone}>{pin.label}</Badge>
      </span>
      <span className="text-xs text-ink-muted">
        {agent.last_login_at ? "Has signed in" : "Has not signed in yet"}
      </span>
      {arrivalLines(agent.arrival).map((line, n) =>
        n === 0 ? (
          <Badge key={line.text} tone={line.arrived ? "ok" : "warning"}>{line.text}</Badge>
        ) : (
          <span key={line.text} className="text-xs text-ink-muted">{line.text}</span>
        ),
      )}
      {agent.locked && agent.locked_until ? (
        <span className="text-xs text-ink-muted">
          Until <span className="font-mono">{formatDateTimeLagos(agent.locked_until)}</span>
        </span>
      ) : agent.has_pin && agent.pin_set_at ? (
        <span className="text-xs text-ink-muted">
          Issued <span className="font-mono">{formatDateTimeLagos(agent.pin_set_at)}</span>
        </span>
      ) : null}
    </span>
  );
}

function AdminActions({
  agent,
  editing,
  onEdit,
  onGeneratePin,
  onChanged,
  className,
}: {
  agent: Agent;
  editing: boolean;
  onEdit: () => void;
  onGeneratePin: () => void;
  onChanged: () => void;
  className?: string;
}) {
  const pu = agent.assignment?.polling_unit;
  async function unlock() {
    if (!window.confirm(`Unlock sign-in for ${agent.full_name}? Their PIN stays the same.`)) return;
    try {
      await api(`/agents/${agent.id}/unlock`, { method: "POST" });
      onChanged();
    } catch (e) {
      window.alert(errorText(e));
    }
  }
  return (
    <span className={className}>
      {agent.is_active ? (
        <button type="button" onClick={onEdit} aria-expanded={editing} className="min-h-11 font-bold text-brand">
          {pu ? "Move" : "Assign"}
        </button>
      ) : null}
      {agent.is_active ? (
        <button type="button" onClick={onGeneratePin} className="min-h-11 whitespace-nowrap font-bold text-brand">
          Generate PIN
        </button>
      ) : null}
      {agent.locked ? (
        <button type="button" onClick={() => void unlock()} className="min-h-11 font-bold text-brand">
          Unlock
        </button>
      ) : null}
    </span>
  );
}

export interface AgentRowProps {
  agent: Agent;
  /** The election whose list a Move or Assign changes. */
  electionId: string;
  /** Highlight this election among the agent's chips (the tab in view). */
  highlight?: string;
  canEdit: boolean;
  calling: boolean;
  onLogged: () => void;
  editing: boolean;
  onEdit: () => void;
  onGeneratePin: () => void;
  onChanged: () => void;
  notes?: string | null;
}

export const AGENT_TH = "border-b border-line px-3 py-3 text-left text-xs font-bold uppercase tracking-[0.4px] text-ink-muted";

export function AgentTableHead({ canEdit, calling }: { canEdit: boolean; calling: boolean }) {
  return (
    <thead>
      <tr className="bg-surface-sunken">
        <th scope="col" className={AGENT_TH}>Agent</th>
        <th scope="col" className={AGENT_TH}>{calling ? "Phone and calls" : "Phone"}</th>
        <th scope="col" className={AGENT_TH}>Polling unit</th>
        <th scope="col" className={AGENT_TH}>PIN and sign-in</th>
        {canEdit ? (
          <th scope="col" className={`${AGENT_TH} text-right`}>
            <span className="sr-only">Actions</span>
          </th>
        ) : null}
      </tr>
    </thead>
  );
}

/** The elections an agent covers at their polling unit that day, one chip each (text, no colour code). */
export function ElectionChips({ agent, highlight }: { agent: Agent; highlight?: string }) {
  if (!agent.elections?.length) return null;
  return (
    <span className="flex flex-wrap gap-1" aria-label="Elections">
      {agent.elections.map((e) => (
        <span
          key={e.id}
          className={
            e.id === highlight
              ? "inline-flex items-center rounded-md border border-brand bg-brand px-1.5 py-0.5 text-[11px] font-bold text-on-brand"
              : "inline-flex items-center rounded-md border border-line bg-surface-sunken px-1.5 py-0.5 text-[11px] font-bold text-ink-secondary"
          }
        >
          {e.short_label}
        </span>
      ))}
    </span>
  );
}

export function AgentRow({ agent, electionId, highlight, canEdit, calling, onLogged, editing, onEdit, onGeneratePin, onChanged, notes }: AgentRowProps) {
  const pu = agent.assignment?.polling_unit;
  return (
    <>
      <tr className="border-t border-line-soft align-top">
        <td className="px-3 py-3">
          <span className="flex flex-col gap-1">
            <span className="font-bold">{agent.full_name}</span>
            <ElectionChips agent={agent} highlight={highlight} />
            {notes ? <span className="text-xs text-ink-muted">{notes}</span> : null}
            {calling ? <OtherNames agent={agent} /> : null}
          </span>
        </td>
        <td className="px-3 py-3">
          {calling && agent.is_active ? (
            <CallActions agent={callable(agent)} onLogged={onLogged} />
          ) : (
            <span className="font-mono text-[13px]">{formatPhone(agent.phone)}</span>
          )}
        </td>
        <td className="px-3 py-3">
          <span className="flex flex-col gap-0.5">
            {pu ? <PuCode code={pu.code} className="text-[13px]" /> : <span className="font-mono text-[13px] font-semibold">—</span>}
            <span className="text-[13px] text-ink-muted">
              {pu ? `${pu.name} · ${areaName(pu.ward_name)} · ${areaName(pu.lga_name)}` : "Not on this election's list"}
            </span>
          </span>
        </td>
        <td className="px-3 py-3">
          <AgentStatus agent={agent} />
        </td>
        {canEdit ? (
          <td className="px-3 py-3 text-right">
            <AdminActions
              agent={agent}
              editing={editing}
              onEdit={onEdit}
              onGeneratePin={onGeneratePin}
              onChanged={onChanged}
              className="inline-flex flex-col items-end"
            />
          </td>
        ) : null}
      </tr>
      {editing ? (
        <tr className="bg-surface-sunken">
          <td colSpan={5} className="px-3 py-3">
            <AssignForm agentId={agent.id} electionId={electionId} assignment={agent.assignment} onDone={onChanged} />
          </td>
        </tr>
      ) : null}
    </>
  );
}

/** Phone-width screens: the same agent as a card, Call within thumb reach. */
export function AgentCard({ agent, electionId, highlight, canEdit, calling, onLogged, editing, onEdit, onGeneratePin, onChanged, notes }: AgentRowProps) {
  const pu = agent.assignment?.polling_unit;
  return (
    <li className="flex flex-col gap-3 border-t border-line-soft px-4 py-4">
      <div className="flex flex-col gap-1">
        <span className="text-[16px] font-bold">{agent.full_name}</span>
        <ElectionChips agent={agent} highlight={highlight} />
        {pu ? (
          <span className="text-[13px] text-ink-secondary">
            <PuCode code={pu.code} /> · {pu.name}
          </span>
        ) : (
          <span className="text-[13px] text-ink-muted">Not on this election&apos;s list</span>
        )}
        {notes ? <span className="text-xs text-ink-muted">{notes}</span> : null}
        {calling ? <OtherNames agent={agent} /> : null}
      </div>
      {calling && agent.is_active ? (
        <CallActions agent={callable(agent)} onLogged={onLogged} />
      ) : (
        <span className="font-mono text-[14px]">{formatPhone(agent.phone)}</span>
      )}
      <AgentStatus agent={agent} />
      {canEdit ? (
        <AdminActions
          agent={agent}
          editing={editing}
          onEdit={onEdit}
          onGeneratePin={onGeneratePin}
          onChanged={onChanged}
          className="flex flex-wrap gap-x-5"
        />
      ) : null}
      {editing ? (
        <div className="rounded-xl bg-surface-sunken p-3">
          <AssignForm agentId={agent.id} electionId={electionId} assignment={agent.assignment} onDone={onChanged} />
        </div>
      ) : null}
    </li>
  );
}

/** Give an agent a PU on the election's list. If the PU has someone for it, ask before replacing them. */
export function AssignForm({
  agentId,
  electionId,
  assignment,
  onDone,
}: {
  agentId: string;
  electionId: string;
  assignment: Assignment | null;
  onDone: () => void;
}) {
  const [code, setCode] = useState("");
  const [conflict, setConflict] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function save(replace: boolean) {
    setError(null);
    setBusy(true);
    try {
      await api("/assignments", {
        method: "PUT",
        json: { agent_id: agentId, pu_code: code.trim(), replace, election_ids: [electionId] },
      });
      onDone();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && !replace) setConflict(e.message);
      else setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!assignment) return;
    setBusy(true);
    try {
      await api(`/assignments/${assignment.id}`, { method: "DELETE" });
      onDone();
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  }

  return (
    <form
      className="flex flex-wrap items-end gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        setConflict(null);
        void save(false);
      }}
    >
      <div className="min-w-[220px]">
        <Field
          id={`pu-${agentId}`}
          label="Polling unit code"
          mono
          placeholder="31-12-02-006"
          required
          pattern={PU_CODE_PATTERN}
          title={PU_CODE_HINT}
          value={code}
          onChange={(e) => {
            setCode(e.target.value);
            setConflict(null);
          }}
        />
      </div>
      <Button type="submit" disabled={busy}>
        Save
      </Button>
      {assignment ? (
        <Button variant="secondary" disabled={busy} onClick={() => void remove()}>
          Remove from <PuCode code={assignment.polling_unit.code} />
        </Button>
      ) : null}
      {conflict ? (
        <div className="flex w-full flex-wrap items-center gap-3">
          <Notice tone="warning" className="flex-1">{conflict}</Notice>
          <Button disabled={busy} onClick={() => void save(true)}>
            Replace them
          </Button>
        </div>
      ) : null}
      {error ? <Notice tone="error" className="w-full">{error}</Notice> : null}
      <p className="m-0 w-full text-[13px] text-ink-muted">Changes this election&apos;s list. An agent at another polling unit that day leaves it for every election there.</p>
    </form>
  );
}

/** Put an agent (found by phone) on a polling unit with no agent for the election. */
export function AssignByPhone({ puCode, electionId, onDone }: { puCode: string; electionId: string; onDone: () => void }) {
  const [phone, setPhone] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    const term = phoneSearchTerm(phone);
    if (term.length !== 10) {
      setError("Type the agent's full phone number.");
      return;
    }
    setBusy(true);
    try {
      const found = await api<Page<Agent>>(`/agents?q=${term}&limit=2&election=${electionId}`);
      const agent = found.items.find((a) => a.phone?.endsWith(term));
      if (!agent) {
        setError("No active agent has that number. Add the agent, or import the state's list.");
        setBusy(false);
        return;
      }
      if (agent.assignment) {
        const ok = window.confirm(
          `${agent.full_name} is at ${agent.assignment.polling_unit.code} that day. Move them to ${puCode}? They leave it for every election there.`,
        );
        if (!ok) {
          setBusy(false);
          return;
        }
      }
      await api("/assignments", { method: "PUT", json: { agent_id: agent.id, pu_code: puCode, election_ids: [electionId] } });
      onDone();
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-2">
      <div className="flex items-end gap-2">
        <div className="flex-1">
          <Field
            id={`assign-${puCode}`}
            label="Agent's phone number"
            mono
            type="tel"
            required
            value={phone}
            onChange={(e) => setPhone(e.target.value)}
          />
        </div>
        <Button type="submit" disabled={busy}>
          Assign
        </Button>
      </div>
      {error ? <Notice tone="error">{error}</Notice> : null}
    </form>
  );
}
