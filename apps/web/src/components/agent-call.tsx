"use client";

import { WithPuCodes } from "@/components/pu-code";
import { createContext, use, useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Badge, Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import {
  callTime,
  lastCallText,
  NO_OUTCOME,
  NOTE_MAX,
  noteProblem,
  outcomeLabel,
  outcomeTone,
  OUTCOMES,
  PHONE_MAY_BE_WRONG,
  telHref,
  type CallOutcome,
  type CallRecord,
} from "@/lib/calls/calls";
import { cn } from "@/lib/cn";
import { formatPhone } from "@/lib/format/phone";

/** What the Call button needs to know about an agent. */
export interface CallableAgent {
  id: string;
  name: string;
  phone: string | null;
  /** Voice and typed calling: no full number, only its last 4 digits ("8103"). */
  phone_last4?: string | null;
  phone_may_be_wrong?: boolean;
  last_call?: CallRecord | null;
  /** "31-12-02-006 · NLA", shown in the outcome panel. */
  where?: string;
}

interface Pending {
  agent: CallableAgent;
  call: CallRecord | null;
  error: string | null;
  onLogged?: () => void;
  /** "Save 'gang' as another name for Gyang Dung" (voice calling). */
  offer?: string | null;
}

/** The call as POST /agents/{id}/calls?dial=true answers it: the number to dial, never shown. */
export type StartedCall = CallRecord & { dial?: string | null };

export interface StartOptions {
  /** Ask the server for the number to dial (voice calling never has it). */
  dial?: boolean;
  /** Another name to offer to save once the call has started. */
  offer?: string | null;
}

interface CallState {
  start: (agent: CallableAgent, onLogged?: () => void, opts?: StartOptions) => Promise<StartedCall | null>;
  pending: Pending | null;
  done: () => void;
}

const CallContext = createContext<CallState | null>(null);

function message(e: unknown): string {
  return e instanceof ApiError ? e.message : String(e);
}

/**
 * One "How did the call go?" panel for the whole room. Pressing Call records
 * the call (the tel: link dials at the same time) and opens the panel, which
 * <CallOutcomePanel /> shows (placed inside the themed room frame).
 */
export function CallProvider({ children }: { children: ReactNode }) {
  const [pending, setPending] = useState<Pending | null>(null);

  const start = useCallback((agent: CallableAgent, onLogged?: () => void, opts?: StartOptions) => {
    setPending({ agent, call: null, error: null, onLogged, offer: opts?.offer ?? null });
    return api<StartedCall>(`/agents/${agent.id}/calls${opts?.dial ? "?dial=true" : ""}`, { method: "POST" }).then(
      (answer) => {
        // Keep the number out of React state: only the tel: link needs it.
        const record: CallRecord = { ...answer };
        delete (record as StartedCall).dial;
        setPending((p) => (p && p.agent.id === agent.id ? { ...p, call: record } : p));
        return answer;
      },
      (e: unknown) => {
        setPending((p) => (p && p.agent.id === agent.id ? { ...p, error: message(e) } : p));
        return null;
      },
    );
  }, []);

  // The open panel, for done(): refresh the screen that pressed Call, once.
  const current = useRef<Pending | null>(null);
  useEffect(() => {
    current.current = pending;
  }, [pending]);
  const done = useCallback(() => {
    const p = current.current;
    setPending(null);
    p?.onLogged?.();
  }, []);

  return <CallContext value={{ start, pending, done }}>{children}</CallContext>;
}

function useCalls(): CallState {
  const calls = use(CallContext);
  if (!calls) throw new Error("Call buttons must be inside <CallProvider>");
  return calls;
}

/** Start a call from code (voice calling): records it and opens "How did the call go?". The caller dials. */
export function useStartCall(): CallState["start"] {
  return useCalls().start;
}

/** Where the outcome panel renders: inside the room frame, so it follows light/dark. */
export function CallOutcomePanel() {
  const { pending, done } = useCalls();
  return <OutcomeDialog pending={pending} onDone={done} />;
}

const ACTION =
  "inline-flex min-h-11 items-center justify-center gap-2 rounded-[10px] px-4 text-[14px] font-bold whitespace-nowrap";
const PRIMARY = `${ACTION} bg-brand text-on-brand`;
const SECONDARY = `${ACTION} border-[1.5px] border-line text-ink`;

/** The Call link (tel:) that also records the call and asks how it went. */
export function CallLink({
  agent,
  onLogged,
  onCalled,
  className,
  children = "Call",
}: {
  agent: CallableAgent;
  onLogged?: () => void;
  /** Right after the press (e.g. quick find closes itself). */
  onCalled?: () => void;
  className?: string;
  children?: ReactNode;
}) {
  const { start } = useCalls();
  if (!agent.phone) return null;
  return (
    <a
      href={telHref(agent.phone)}
      // The link dials; this records the call and opens "How did the call go?".
      onClick={() => {
        onCalled?.();
        start(agent, onLogged);
      }}
      className={cn(PRIMARY, className)}
    >
      <svg width="16" height="16" viewBox="0 0 20 20" aria-hidden="true">
        <path
          d="M6.6 2.8 8.4 6.6c.2.5.1 1-.3 1.4L6.8 9.3a10 10 0 0 0 3.9 3.9l1.3-1.3c.4-.4.9-.5 1.4-.3l3.8 1.8c.5.2.8.8.7 1.3l-.5 2.4c-.1.6-.6 1-1.2 1A15 15 0 0 1 1.9 3.9c0-.6.4-1.1 1-1.2l2.4-.5c.5-.1 1.1.2 1.3.6Z"
          fill="currentColor"
        />
      </svg>
      {children}
    </a>
  );
}

export function CopyNumber({ phone, className }: { phone: string; className?: string }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const t = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(t);
  }, [copied]);
  return (
    <button
      type="button"
      className={cn(SECONDARY, className)}
      onClick={() => navigator.clipboard?.writeText(phone).then(() => setCopied(true), () => undefined)}
      aria-live="polite"
    >
      {copied ? "Copied" : "Copy number"}
    </button>
  );
}

export function PhoneFlag() {
  return <Badge tone="warning">{PHONE_MAY_BE_WRONG}</Badge>;
}

/** "Last call 23:41 · Bestman · No answer" (the time in IBM Plex Mono). */
export function LastCall({ call, className }: { call: CallRecord | null | undefined; className?: string }) {
  if (!call) return <span className={cn("text-[13px] text-ink-muted", className)}>Never called</span>;
  return (
    <span className={cn("text-[13px] text-ink-secondary", className)} title={lastCallText(call)}>
      Last call <span className="font-mono font-semibold">{callTime(call.started_at)}</span> · {call.caller_name} ·{" "}
      <span className={cn("font-bold", call.outcome === null && "font-semibold text-ink-muted")}>{outcomeLabel(call.outcome)}</span>
    </span>
  );
}

/** Phone number, Call, Copy number, the phone flag and the last call. */
export function CallActions({
  agent,
  onLogged,
  showLastCall = true,
  className,
}: {
  agent: CallableAgent;
  onLogged?: () => void;
  showLastCall?: boolean;
  className?: string;
}) {
  if (!agent.phone) return <span className="text-[13px] text-ink-muted">No phone number</span>;
  return (
    <div className={cn("flex min-w-0 flex-col items-start gap-2", className)}>
      <span className="flex flex-wrap items-center gap-2">
        <span className="whitespace-nowrap font-mono text-[15px] font-semibold">{formatPhone(agent.phone)}</span>
        {agent.phone_may_be_wrong ? <PhoneFlag /> : null}
      </span>
      <span className="flex flex-wrap gap-2">
        <CallLink agent={agent} onLogged={onLogged} />
        <CopyNumber phone={agent.phone} />
      </span>
      {showLastCall ? <LastCall call={agent.last_call} /> : null}
    </div>
  );
}

/** Latest calls (PU page): newest first, time in Lagos, who called, outcome, note. */
export function CallHistory({ calls, agentName }: { calls: CallRecord[]; agentName?: string | null }) {
  if (calls.length === 0) return <p className="m-0 text-[14px] text-ink-muted">No calls yet.</p>;
  return (
    <ol className="m-0 flex list-none flex-col p-0">
      {calls.map((c) => (
        <li key={c.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 border-t border-line-soft py-2.5 first:border-t-0">
          <span className="w-[108px] flex-none whitespace-nowrap font-mono text-[13px] font-semibold">{callTime(c.started_at)}</span>
          <Badge tone={outcomeTone(c.outcome)}>{c.outcome_label}</Badge>
          <span className="text-[14px]">
            {c.caller_name}
            {agentName && c.agent_name !== agentName ? (
              <span className="text-ink-muted"> called {c.agent_name} (previous agent)</span>
            ) : null}
          </span>
          {c.note ? <span className="w-full pl-0 text-[13px] text-ink-secondary sm:pl-[120px]">“{c.note}”</span> : null}
        </li>
      ))}
    </ol>
  );
}

function OutcomeDialog({ pending, onDone }: { pending: Pending | null; onDone: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const id = useId();
  const [choice, setChoice] = useState<CallOutcome | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const open = pending !== null;

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) {
      setChoice(null);
      setNote("");
      setBusy(false);
      setError(null);
      d.showModal();
      // Nothing is chosen yet: start on the title (no ring), not on "Reached".
      title.current?.focus();
    } else if (!open && d.open) d.close();
  }, [open]);

  const problem = noteProblem(note);
  const call = pending?.call ?? null;

  async function save() {
    if (!call || !choice || problem) return;
    setBusy(true);
    setError(null);
    try {
      await api<CallRecord>(`/calls/${call.id}/outcome`, {
        method: "POST",
        json: { outcome: choice, note: note.trim() || null },
      });
      onDone();
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  }

  return (
    <dialog
      ref={ref}
      aria-labelledby={`${id}-title`}
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onDone();
      }}
      className="m-auto max-h-[calc(100dvh-24px)] w-[min(520px,calc(100vw-24px))] rounded-2xl border border-line bg-surface p-0 text-ink backdrop:bg-black/50"
    >
      {pending ? (
        <div className="flex flex-col gap-4 p-5 sm:p-6">
          <div className="flex flex-col gap-1">
            <h2 ref={title} tabIndex={-1} data-focus-ring="none" id={`${id}-title`} className="m-0 text-xl font-extrabold outline-none">
              How did the call go?
            </h2>
            <p className="m-0 text-[15px] font-bold">{pending.agent.name}</p>
            <p className="m-0 text-[13px] text-ink-muted">
              {pending.agent.where ? <><WithPuCodes text={pending.agent.where} /> · </> : null}
              <span className="whitespace-nowrap font-mono font-semibold">
                {pending.agent.phone ? formatPhone(pending.agent.phone) : pending.agent.phone_last4 ? `…${pending.agent.phone_last4}` : ""}
              </span>
            </p>
          </div>

          {pending.offer && call ? <AliasOffer key={call.id} agent={pending.agent} alias={pending.offer} /> : null}

          {pending.error ? (
            <Notice tone="error">The call was not recorded: {pending.error}</Notice>
          ) : !call ? (
            <p className="m-0 text-[13px] text-ink-muted" role="status">Recording the call…</p>
          ) : null}

          <div role="radiogroup" aria-label="Outcome" className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            {OUTCOMES.map((o) => {
              const on = choice === o.value;
              return (
                <button
                  key={o.value}
                  type="button"
                  role="radio"
                  aria-checked={on}
                  disabled={busy || !!pending.error}
                  onClick={() => setChoice(o.value)}
                  className={cn(
                    "min-h-12 rounded-xl border-[1.5px] px-3 text-[15px] font-bold disabled:opacity-60",
                    on ? "border-brand bg-brand text-on-brand" : "border-line bg-surface text-ink hover:bg-surface-sunken",
                  )}
                >
                  {o.label}
                </button>
              );
            })}
          </div>

          <div className="flex flex-col gap-1.5">
            <label htmlFor={`${id}-note`} className="text-[13px] font-bold text-ink-muted">
              Note (optional)
            </label>
            <textarea
              id={`${id}-note`}
              rows={2}
              maxLength={NOTE_MAX + 40}
              value={note}
              onChange={(e) => setNote(e.target.value)}
              disabled={busy || !!pending.error}
              className="min-h-11 w-full rounded-xl border-[1.5px] border-line bg-surface px-3 py-2 text-[15px] text-ink"
              placeholder="e.g. Network poor in the area; will try again at 10:00"
            />
            <span className={cn("self-end font-mono text-xs", problem ? "text-alert-fg" : "text-ink-muted")}>
              {note.trim().length}/{NOTE_MAX}
            </span>
          </div>

          {problem ? <Notice tone="warning">{problem}</Notice> : null}
          {error ? <Notice tone="error">{error}</Notice> : null}

          <div className="flex flex-wrap-reverse justify-end gap-3">
            <button type="button" className={SECONDARY} disabled={busy} onClick={onDone}>
              Close without saving
            </button>
            <button
              type="button"
              className={cn(PRIMARY, "min-h-12 px-6 text-[15px] disabled:opacity-60")}
              disabled={busy || !call || !choice || !!problem}
              onClick={() => void save()}
            >
              {busy ? "Saving…" : "Save"}
            </button>
          </div>
          <p className="m-0 text-xs text-ink-muted">Closed without a choice, the call is kept as “{NO_OUTCOME}”.</p>
        </div>
      ) : null}
    </dialog>
  );
}

/**
 * After a voice call to someone whose name is not what was heard: one tap
 * saves what was heard as another name (admins, super admins, coordinators
 * in their area; the server checks and audits agent.alias_added).
 */
function AliasOffer({ agent, alias }: { agent: CallableAgent; alias: string }) {
  const [state, setState] = useState<"offer" | "saving" | "saved" | { error: string }>("offer");
  async function save() {
    setState("saving");
    try {
      await api(`/agents/${agent.id}/aliases`, { method: "POST", json: { alias } });
      setState("saved");
    } catch (e) {
      setState({ error: message(e) });
    }
  }
  if (state === "saved") {
    return (
      <p role="status" className="m-0 text-[13px] text-ink-secondary">
        Saved: “{alias}” is now another name for {agent.name}.
      </p>
    );
  }
  return (
    <div className="flex flex-col gap-1">
      <button
        type="button"
        onClick={() => void save()}
        disabled={state === "saving"}
        className="min-h-11 self-start text-left text-[13px] font-bold text-brand underline underline-offset-2"
      >
        Save “{alias}” as another name for {agent.name}
      </button>
      {typeof state === "object" ? <Notice tone="error">Not saved: {state.error}</Notice> : null}
    </div>
  );
}
