"use client";

import { useEffect, useId, useState } from "react";
import { Button, Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import type { Agent, AgentAlias } from "@/lib/api/types";

const ALIAS_MAX = 80;

function errorText(e: unknown): string {
  return e instanceof ApiError ? e.message : String(e);
}

/**
 * "Other names: Mama Ngozi, Baba Gyang" under an agent's name, and the small
 * editor to add or remove them (spec 8.22): admins, super admins and
 * coordinators in their area (the API checks; audited). Voice and typed
 * calling search them. Never on the live site or shown to executives.
 */
export function OtherNames({ agent }: { agent: Pick<Agent, "id" | "full_name" | "aliases"> }) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [names, setNames] = useState<AgentAlias[] | null>(agent.aliases ?? null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // The editor reads the list fresh (Find agent's answers do not carry it).
  useEffect(() => {
    if (!open) return;
    let stop = false;
    api<AgentAlias[]>(`/agents/${agent.id}/aliases`).then(
      (rows) => !stop && setNames(rows),
      (e: unknown) => !stop && setError(errorText(e)),
    );
    return () => {
      stop = true;
    };
  }, [open, agent.id]);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    const alias = text.trim().replace(/\s+/g, " ");
    if (!alias) return;
    setBusy(true);
    setError(null);
    try {
      const row = await api<AgentAlias>(`/agents/${agent.id}/aliases`, { method: "POST", json: { alias } });
      setNames((n) => (n?.some((x) => x.id === row.id) ? n : [...(n ?? []), row]));
      setText("");
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  async function remove(row: AgentAlias) {
    setBusy(true);
    setError(null);
    try {
      await api(`/agents/${agent.id}/aliases/${row.id}`, { method: "DELETE" });
      setNames((n) => (n ?? []).filter((x) => x.id !== row.id));
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  const list = names ?? [];
  return (
    <span className="flex flex-col gap-1 text-[13px]">
      <span className="flex flex-wrap items-center gap-x-2">
        {list.length ? (
          <span className="text-ink-secondary">
            Other names: {list.map((a) => a.alias).join(", ")}
          </span>
        ) : null}
        <button
          type="button"
          onClick={() => setOpen((o) => !o)}
          aria-expanded={open}
          aria-controls={`${id}-names`}
          className="min-h-11 font-bold text-brand"
        >
          {open ? "Done" : list.length ? "Edit other names" : "Add another name"}
        </button>
      </span>
      {open ? (
        <span id={`${id}-names`} className="flex flex-col gap-2 rounded-xl bg-surface-sunken p-3">
          {list.length ? (
            <ul className="m-0 flex list-none flex-col gap-1 p-0" aria-label={`Other names for ${agent.full_name}`}>
              {list.map((a) => (
                <li key={a.id} className="flex items-center justify-between gap-3">
                  <span>{a.alias}</span>
                  <button type="button" disabled={busy} onClick={() => void remove(a)} className="min-h-11 px-2 font-bold text-alert-fg">
                    Remove<span className="sr-only"> {a.alias}</span>
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <span className="text-ink-muted">No other names yet. Voice and typed calling also search these.</span>
          )}
          <form onSubmit={(e) => void add(e)} className="flex flex-wrap items-end gap-2">
            <label className="flex min-w-[12rem] flex-1 flex-col gap-1">
              <span className="font-bold text-ink-secondary">Another name for {agent.full_name}</span>
              <input
                value={text}
                onChange={(e) => setText(e.target.value)}
                maxLength={ALIAS_MAX}
                placeholder="e.g. Mama Ngozi"
                className="min-h-11 rounded-[10px] border-[1.5px] border-line bg-surface px-3 text-[15px] text-ink"
              />
            </label>
            <Button type="submit" disabled={busy || !text.trim()}>
              Add
            </Button>
          </form>
          {error ? <Notice tone="error">{error}</Notice> : null}
        </span>
      ) : null}
    </span>
  );
}
