"use client";

import { useEffect, useId, useRef, useState } from "react";
import { SmsMessageStatus, useSmsState } from "@/components/sms-status";
import { Button, Notice } from "@/components/ui";
import { spacedPin, type Deliver } from "@/lib/agents/pins";
import { api, ApiError } from "@/lib/api/client";
import type { Agent, IssuedPin } from "@/lib/api/types";
import type { SmsMessage } from "@/lib/sms/sms";
import { formatPhone } from "@/lib/format/phone";

type Step = "confirm" | "shown" | "sms";

/**
 * Generate a new PIN for one agent (admins only). Confirm first: it replaces
 * the current PIN and signs the agent out. "Show": the PIN is shown once,
 * here only; closing the dialog forgets it. "Send by SMS": it is queued and
 * the dialog follows the message (it takes effect when eBulkSMS accepts it).
 */
export function PinDialog({
  agent,
  onClose,
}: {
  agent: Agent | null;
  /** changed: a new PIN was issued (the list should reload). */
  onClose: (changed: boolean) => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  const [step, setStep] = useState<Step>("confirm");
  const [pin, setPin] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const [deliver, setDeliver] = useState<Deliver>("show");
  const [message, setMessage] = useState<SmsMessage | null>(null);
  const { state: sms } = useSmsState();
  const smsReady = sms?.ready === true;

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (agent && !d.open) {
      setStep("confirm");
      setPin(null);
      setError(null);
      setBusy(false);
      setCopied(false);
      setDeliver("show");
      setMessage(null);
      d.showModal();
    } else if (!agent && d.open) d.close();
  }, [agent]);

  function close() {
    const changed = step !== "confirm";
    setPin(null); // forget it
    onClose(changed);
  }

  async function generate() {
    if (!agent) return;
    setError(null);
    setBusy(true);
    try {
      const issued = await api<IssuedPin>(`/agents/${agent.id}/pin`, {
        method: "POST",
        json: { deliver },
      });
      if (deliver === "sms" && issued.sms) {
        setMessage(issued.sms);
        setStep("sms");
      } else {
        setPin(issued.pin);
        setStep("shown");
      }
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function copy() {
    if (!pin) return;
    try {
      await navigator.clipboard.writeText(pin);
      setCopied(true);
    } catch {
      setError("Copy did not work here. Read the PIN from the screen.");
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
      className="m-auto w-[min(520px,calc(100vw-32px))] rounded-2xl border border-line bg-surface p-0 text-ink backdrop:bg-black/50"
    >
      {agent ? (
        <div className="flex flex-col gap-4 p-6">
          <div className="flex flex-col gap-1">
            <h2 id={`${id}-title`} className="m-0 text-xl font-extrabold">
              {step === "confirm" ? "Generate a new PIN" : step === "sms" ? "PIN sent by SMS" : "New PIN"}
            </h2>
            <p className="m-0 text-[15px] font-bold">{agent.full_name}</p>
            <p className="m-0 font-mono text-[13px] text-ink-muted">
              {formatPhone(agent.phone)}
              {agent.assignment ? <> · <span className="whitespace-nowrap">{agent.assignment.polling_unit.code}</span></> : null}
            </p>
          </div>

          {step === "confirm" ? (
            <>
              <Notice tone="warning">
                {deliver === "sms"
                  ? "The new PIN replaces the current one when eBulkSMS accepts the message, and signs the agent out then. If the message cannot go, nothing changes."
                  : `This replaces the current PIN and signs the agent out.${agent.has_pin ? " Their old PIN stops working at once." : ""}`}
              </Notice>
              <fieldset className="m-0 flex flex-col gap-1 border-0 p-0">
                <legend className="mb-1 text-[15px] font-bold">How will the agent get it?</legend>
                <label className="flex min-h-11 items-center gap-3 rounded-lg px-2 text-[15px]">
                  <input
                    type="radio"
                    name={`${id}-deliver`}
                    checked={deliver === "show"}
                    onChange={() => setDeliver("show")}
                    className="size-5 accent-brand"
                  />
                  Show it here; I will share it myself
                </label>
                <label className={`flex min-h-11 items-center gap-3 rounded-lg px-2 text-[15px] ${smsReady ? "" : "text-ink-muted"}`}>
                  <input
                    type="radio"
                    name={`${id}-deliver`}
                    disabled={!smsReady}
                    checked={deliver === "sms"}
                    onChange={() => setDeliver("sms")}
                    className="size-5 accent-brand"
                  />
                  Send by SMS{agent.phone ? <span className="font-mono text-[13px] text-ink-muted">to …{agent.phone.slice(-4)}</span> : null}
                  {!smsReady ? (
                    <span className="rounded-full bg-st-none-bg px-2.5 py-1 text-xs font-bold text-st-none-fg">
                      Not set up yet
                    </span>
                  ) : sms?.paused ? (
                    <span className="rounded-full bg-alert-bg px-2.5 py-1 text-xs font-bold text-alert-fg">Paused: it will wait</span>
                  ) : null}
                </label>
              </fieldset>
              {error ? <Notice tone="error">{error}</Notice> : null}
              <div className="flex flex-wrap justify-end gap-3">
                <Button variant="secondary" onClick={close} disabled={busy}>
                  Cancel
                </Button>
                <Button onClick={() => void generate()} disabled={busy}>
                  {busy ? "Generating…" : deliver === "sms" ? "Send PIN by SMS" : "Generate PIN"}
                </Button>
              </div>
            </>
          ) : step === "sms" && message ? (
            <>
              <SmsMessageStatus first={message} />
              <Notice tone="info">
                The PIN is not shown to anyone here. It takes effect when eBulkSMS accepts the message; this
                status follows it. If it fails, resend it (a new PIN) or close and show a PIN instead.
              </Notice>
              <div className="flex justify-end">
                <Button onClick={close}>Done</Button>
              </div>
            </>
          ) : (
            <>
              <p
                aria-label={`PIN ${pin?.split("").join(" ")}`}
                className="m-0 rounded-xl border-2 border-ink bg-surface-sunken py-4 text-center font-mono text-[44px] font-semibold tracking-[0.12em]"
              >
                {pin ? spacedPin(pin) : ""}
              </p>
              <div className="flex flex-wrap items-center gap-3">
                <Button variant="secondary" onClick={() => void copy()}>
                  {copied ? "Copied" : "Copy"}
                </Button>
                {copied ? <span className="text-[13px] text-ink-muted">Clear it from your clipboard after you share it.</span> : null}
              </div>
              <Notice tone="info">
                This PIN will not be shown again. Share it with the agent yourself (call, WhatsApp or a
                printed slip). If it is lost, generate a new one.
              </Notice>
              {error ? <Notice tone="error">{error}</Notice> : null}
              <div className="flex justify-end">
                <Button onClick={close}>Done</Button>
              </div>
            </>
          )}
        </div>
      ) : null}
    </dialog>
  );
}
