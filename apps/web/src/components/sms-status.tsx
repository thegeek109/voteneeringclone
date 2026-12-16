"use client";

import { useCallback, useEffect, useState } from "react";
import { Badge, Button, Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import {
  balanceLine,
  pausedLine,
  phoneTail,
  smsDetail,
  smsSettled,
  smsStatusLabel,
  type SmsMessage,
  type SmsState,
} from "@/lib/sms/sms";

const POLL_MS = 4_000;

/** GET /sms/status, asked again every ``everyMs`` (0: once). */
export function useSmsState(everyMs = 0): { state: SmsState | null; reload: () => void } {
  const [state, setState] = useState<SmsState | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let stop = false;
    const load = () =>
      api<SmsState>("/sms/status").then(
        (s) => !stop && setState(s),
        () => undefined, // not an admin, or offline: nothing shown
      );
    void load();
    const timer = everyMs ? setInterval(load, everyMs) : null;
    return () => {
      stop = true;
      if (timer) clearInterval(timer);
    };
  }, [everyMs, tick]);
  return { state, reload: useCallback(() => setTick((t) => t + 1), []) };
}

/**
 * For super admins on every room screen: sending paused (out of credit, or
 * eBulkSMS refused the account) with Resume, or the balance running low.
 */
export function SmsAlertBanner() {
  const { state, reload } = useSmsState(60_000);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!state) return null;
  const paused = pausedLine(state);
  if (!paused && !state.low_balance) return null;

  async function resume() {
    setBusy(true);
    setError(null);
    try {
      await api("/sms/resume", { method: "POST" });
      reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 rounded-xl border border-alert-fg/40 bg-alert-bg px-4 py-3 text-alert-fg">
      <span className="flex-1 text-[15px] font-bold">
        {paused ?? `SMS balance is low: ${balanceLine(state)} Top up the eBulkSMS account.`}
      </span>
      {paused ? (
        <Button variant="secondary" disabled={busy} onClick={() => void resume()}>
          {busy ? "Resuming…" : "Resume sending"}
        </Button>
      ) : null}
      {error ? <span className="w-full text-sm">{error}</span> : null}
    </div>
  );
}

/** Setup: whether SMS can be sent, the balance (super admins) and the counts. */
export function SmsSummary({ superAdmin }: { superAdmin: boolean }) {
  const { state, reload } = useSmsState(30_000);
  const [busy, setBusy] = useState(false);
  if (!state) return null;

  async function refresh() {
    setBusy(true);
    try {
      await api("/sms/status?refresh=true");
    } finally {
      setBusy(false);
      reload();
    }
  }

  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-line bg-surface px-4 py-3 text-[14px]">
      <span className="font-bold">PINs by SMS</span>
      {state.ready ? (
        <Badge tone={state.paused ? "danger" : "ok"}>{state.paused ? "Paused" : "Ready (eBulkSMS)"}</Badge>
      ) : (
        <Badge tone="none">Not set up</Badge>
      )}
      {superAdmin && state.ready ? (
        <>
          <span className={state.low_balance ? "font-bold text-alert-fg" : "text-ink-secondary"}>{balanceLine(state)}</span>
          <button type="button" onClick={() => void refresh()} disabled={busy} className="min-h-11 text-sm font-bold text-brand">
            {busy ? "Reading…" : "Read balance now"}
          </button>
        </>
      ) : null}
      <span className="font-mono text-[13px] text-ink-muted">
        {state.counts.queued} queued · {state.counts.sent + state.counts.delivered} sent · {state.counts.failed} failed
      </span>
    </div>
  );
}

/** One message's status, followed until it settles; Resend (a new PIN) when it failed. */
export function SmsMessageStatus({ first, onResent }: { first: SmsMessage; onResent?: (m: SmsMessage) => void }) {
  const [m, setM] = useState<SmsMessage>(first);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (smsSettled(m.status)) return;
    const timer = setTimeout(() => {
      api<SmsMessage>(`/sms/messages/${m.id}`).then(setM, () => undefined);
    }, POLL_MS);
    return () => clearTimeout(timer);
  }, [m]);

  async function resend() {
    setBusy(true);
    setError(null);
    try {
      const next = await api<SmsMessage>(`/sms/messages/${m.id}/resend`, { method: "POST" });
      setM(next);
      onResent?.(next);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const s = smsStatusLabel(m.status);
  const detail = smsDetail(m);
  return (
    <div className="flex flex-col gap-2" aria-live="polite">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={s.tone}>{s.label}</Badge>
        <span className="font-mono text-[13px] text-ink-muted">{phoneTail(m.phone_last4)}</span>
        {m.can_resend ? (
          <Button variant="secondary" disabled={busy} onClick={() => void resend()}>
            {busy ? "Sending…" : "Resend (new PIN)"}
          </Button>
        ) : null}
      </div>
      {detail ? <p className="m-0 text-sm text-ink-secondary">{detail}</p> : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
    </div>
  );
}
