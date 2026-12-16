"use client";

import { PuCode } from "@/components/pu-code";
import { useEffect, useId, useRef, useState } from "react";
import { CallLink, LastCall, PhoneFlag, type CallableAgent } from "@/components/agent-call";
import { Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import type { Agent, FoundAgent } from "@/lib/api/types";
import { isQuickFindKey, MATCHED_LABEL, quickFindReady } from "@/lib/calls/calls";
import { cn } from "@/lib/cn";
import { formatPhone } from "@/lib/format/phone";
import { areaName } from "@/lib/format/area";

function callable(a: Agent): CallableAgent {
  const pu = a.assignment?.polling_unit;
  return {
    id: a.id, name: a.full_name, phone: a.phone, phone_may_be_wrong: a.phone_may_be_wrong,
    last_call: a.last_call, where: pu ? `${pu.code} · ${pu.name}` : undefined,
  };
}

/**
 * Find an agent to call: "/" anywhere in the room, or the header button.
 * Name, PU name, PU code or the last 4 digits of the phone. Enter asks
 * "Call … ?" for the first result; Enter again (or Call now) dials.
 */
export function QuickFind() {
  const ref = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const id = useId();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [found, setFound] = useState<{ q: string; items: FoundAgent[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<Agent | null>(null);
  const confirmBox = useRef<HTMLDivElement>(null);

  // Enter asked "Call … ?": Call now takes the focus, so Enter again dials.
  useEffect(() => {
    if (confirm) confirmBox.current?.querySelector<HTMLAnchorElement>("a[href^='tel:']")?.focus();
  }, [confirm]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (!open && isQuickFindKey({ key: e.key, ctrlKey: e.ctrlKey, metaKey: e.metaKey, altKey: e.altKey, target: e.target as HTMLElement | null })) {
        e.preventDefault();
        setOpen(true);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) {
      setText("");
      setFound(null);
      setError(null);
      setConfirm(null);
      d.showModal();
      input.current?.focus();
    } else if (!open && d.open) d.close();
  }, [open]);

  const q = text.trim();
  useEffect(() => {
    if (!open || !quickFindReady(q)) return;
    let stale = false;
    const t = setTimeout(() => {
      api<FoundAgent[]>(`/agents/find?q=${encodeURIComponent(q)}`).then(
        (items) => {
          if (stale) return;
          setFound({ q, items });
          setError(null);
        },
        (e: unknown) => !stale && setError(e instanceof ApiError ? e.message : String(e)),
      );
    }, 200);
    return () => {
      stale = true;
      clearTimeout(t);
    };
  }, [q, open]);

  const items = found && found.q === q && quickFindReady(q) ? found.items : null;
  const close = () => setOpen(false);

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        aria-keyshortcuts="/"
        aria-label="Find agent"
        className="flex min-h-11 min-w-11 flex-none items-center justify-center gap-2 whitespace-nowrap rounded-[10px] border border-line px-3 text-[13px] font-bold text-ink"
      >
        <svg width="16" height="16" viewBox="0 0 20 20" aria-hidden="true">
          <circle cx="8.5" cy="8.5" r="5.5" fill="none" stroke="currentColor" strokeWidth="1.8" />
          <path d="m13 13 4.5 4.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
        </svg>
        {/* Phone: the icon only (the button is still named "Find agent"). */}
        <span className="hidden lg:inline">Find agent</span>
        <kbd className="hidden rounded border border-line px-1.5 font-mono text-[11px] text-ink-muted lg:inline">/</kbd>
      </button>

      <dialog
        ref={ref}
        aria-labelledby={`${id}-title`}
        onCancel={(e) => {
          e.preventDefault();
          if (confirm) setConfirm(null);
          else close();
        }}
        onClick={(e) => {
          if (e.target === ref.current) close(); // backdrop
        }}
        className="mx-auto mb-auto mt-[8dvh] max-h-[84dvh] w-[min(640px,calc(100vw-24px))] rounded-2xl border border-line bg-surface p-0 text-ink backdrop:bg-black/50"
      >
        {open ? (
          <div className="flex flex-col">
            <form
              role="search"
              className="flex items-center gap-2 border-b border-line p-3"
              onSubmit={(e) => {
                e.preventDefault();
                if (items && items[0]) setConfirm(items[0].agent);
              }}
            >
              <label htmlFor={`${id}-q`} id={`${id}-title`} className="sr-only">
                Find an agent to call
              </label>
              <input
                ref={input}
                id={`${id}-q`}
                type="search"
                autoComplete="off"
                value={text}
                onChange={(e) => {
                  setText(e.target.value);
                  setConfirm(null);
                }}
                placeholder="Agent name, PU name, PU code or last 4 digits of the phone"
                className="min-h-12 min-w-0 flex-1 rounded-xl border-[1.5px] border-line bg-surface px-3 text-[16px] text-ink"
              />
              <button type="button" onClick={close} className="min-h-12 rounded-xl px-3 text-[14px] font-bold text-ink-secondary">
                Close
              </button>
            </form>

            {confirm ? (
              <div ref={confirmBox} className="flex flex-col gap-3 p-4" role="alertdialog" aria-label={`Call ${confirm.full_name}?`}>
                <p className="m-0 text-[13px] font-bold uppercase tracking-[0.5px] text-ink-muted">Check who you are calling</p>
                <Who agent={confirm} />
                <div className="flex flex-wrap gap-2">
                  <CallLink agent={callable(confirm)} onCalled={close} className="min-h-12 px-5 text-[15px]">
                    Call now
                  </CallLink>
                  <button
                    type="button"
                    onClick={() => {
                      setConfirm(null);
                      input.current?.focus();
                    }}
                    className="min-h-12 rounded-[10px] border-[1.5px] border-line px-4 text-[14px] font-bold text-ink"
                  >
                    Back
                  </button>
                </div>
                <p className="m-0 text-xs text-ink-muted">Enter calls; Esc goes back.</p>
              </div>
            ) : (
              <div className="max-h-[64dvh] overflow-y-auto">
                {error ? <Notice tone="error" className="m-3">{error}</Notice> : null}
                {!quickFindReady(q) ? (
                  <p className="m-0 p-4 text-[14px] text-ink-muted">
                    Type at least 2 characters. Enter calls the first result after you confirm who it is.
                  </p>
                ) : items === null ? (
                  <p className="m-0 p-4 text-[14px] text-ink-muted" role="status">Searching…</p>
                ) : items.length === 0 ? (
                  <p className="m-0 p-4 text-[14px] text-ink-muted" role="status">No agent in your area matches “{q}”.</p>
                ) : (
                  <ul className="m-0 list-none p-0" aria-label="Agents found">
                    {items.map((f, i) => (
                      <li key={f.agent.id} className={cn("flex flex-wrap items-center gap-3 border-t border-line-soft px-4 py-3 first:border-t-0", i === 0 && "bg-surface-sunken")}>
                        <div className="min-w-0 flex-1">
                          <Who agent={f.agent} matched={f.matched} />
                        </div>
                        <CallLink agent={callable(f.agent)} onCalled={close} />
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </div>
        ) : null}
      </dialog>
    </>
  );
}

function Who({ agent, matched }: { agent: Agent; matched?: FoundAgent["matched"] }) {
  const pu = agent.assignment?.polling_unit;
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <span className="flex flex-wrap items-center gap-2">
        <span className="text-[16px] font-bold">{agent.full_name}</span>
        {agent.phone_may_be_wrong ? <PhoneFlag /> : null}
        {matched ? <span className="text-xs text-ink-muted">matched on {MATCHED_LABEL[matched]?.toLowerCase()}</span> : null}
      </span>
      {pu ? (
        <span className="text-[13px] text-ink-secondary">
          <PuCode code={pu.code} /> · {pu.name} · {areaName(pu.ward_name)} ward · {areaName(pu.lga_name)}
        </span>
      ) : (
        <span className="text-[13px] text-ink-muted">No polling unit</span>
      )}
      <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-mono text-[13px] font-semibold">{formatPhone(agent.phone)}</span>
        <LastCall call={agent.last_call} />
      </span>
    </div>
  );
}
