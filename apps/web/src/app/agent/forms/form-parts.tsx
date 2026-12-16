"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Notice } from "@/components/ui";
import { AGENT_LOGIN } from "@/lib/auth/routes";
import { cn } from "@/lib/cn";
import { formatElectionDate, sheetForm, tabStatus, todaysForms, type FormView } from "@/lib/election-day/day";
import type { ElectionDayState } from "@/lib/election-day/use-election-day";
import type { Outbox } from "@/lib/outbox/outbox";
import { areaName } from "@/lib/format/area";

/** "Kano · Kano Municipal · Sat 6 Feb 2027": the agent's own state and LGA, and the day. */
export function daySubtitle(state: ElectionDayState): string {
  const d = state.day;
  const when = d ? formatElectionDate(d.date) : "Election day";
  return [areaName(d?.state_name), areaName(d?.lga_name), when].filter(Boolean).join(" · ");
}

/** Signed out (on the server or while sending): back to sign-in. */
export function useSignInGuard(signedOut: boolean): void {
  const router = useRouter();
  useEffect(() => {
    if (signedOut) router.replace(AGENT_LOGIN);
  }, [signedOut, router]);
}

export function StatusBadge({ form, className }: { form: FormView; className?: string }) {
  return (
    <span className={cn("inline-block whitespace-nowrap rounded-full px-2.5 py-1 text-[13px] font-bold", form.badgeClassName, className)}>
      {form.label}
    </span>
  );
}

/**
 * One tab per election the agent covers today, each with its status in words
 * (Not sent, Waiting to send, Sent, Needs a fix). Only for an agent with more
 * than one election: with one there is nothing to switch.
 */
export function ElectionTabs({ forms, current }: { forms: FormView[]; current?: string }) {
  const today = todaysForms(forms);
  if (today.length < 2) return null;
  return (
    <nav aria-label="Your elections" className="-mx-4 overflow-x-auto px-4">
      <ul className="flex w-max gap-2">
        {today.map((f) => {
          const on = f.election.id === current;
          const st = tabStatus(f);
          return (
            <li key={f.election.id}>
              <Link
                href={f.href}
                aria-current={on ? "page" : undefined}
                className={cn(
                  "flex min-h-14 flex-col justify-center rounded-xl border-[1.5px] px-3.5 py-1.5 no-underline",
                  on ? "border-brand bg-brand text-on-brand" : "border-line bg-surface text-ink",
                )}
              >
                <span className="whitespace-nowrap text-[15px] font-bold leading-tight">{f.title}</span>
                <span
                  className={cn(
                    "whitespace-nowrap text-[12px] font-semibold",
                    on ? "text-on-brand" : st.key === "fix" ? "text-alert-fg" : st.key === "sent" ? "text-st-ok-fg" : "text-ink-muted",
                  )}
                >
                  {st.label}
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

/** Notices every form screen shares: sample day, offline copy, outbox problems. */
export function DayNotices({ state }: { state: ElectionDayState }) {
  return (
    <>
      {state.sample ? (
        <Notice tone="info">
          <strong>Sample forms.</strong> The election-day service is not switched on yet, so these forms are kept on
          this phone and never sent.
        </Notice>
      ) : null}
      {state.stale ? (
        <Notice tone="info">No connection: showing the forms this phone saw last. Anything you finish is saved on the phone.</Notice>
      ) : null}
      {state.outboxError ? <Notice tone="error">{state.outboxError}</Notice> : null}
      {state.error ? <Notice tone="error">{state.error}</Notice> : null}
    </>
  );
}

export function AgentReported({ form = "EC8A" }: { form?: string }) {
  return (
    <p className="text-[13px] leading-snug text-ink-muted">
      Figures are agent-reported: what you read from the {form} sheet. They are not official or INEC results.
    </p>
  );
}

/** "Result sheet · EC8A", or "Ward collation sheet · EC8B" for a coalition agent. */
export function sheetKicker(state: ElectionDayState): string {
  const c = state.day?.collation;
  return c ? `${c.form_title} · ${c.form}` : `Result sheet · ${sheetForm(state.day)}`;
}

/** The code under the heading: the polling unit's, or the coalition agent's ward or LGA. */
export function SheetCode({ code }: { code: string | null | undefined }) {
  return code ? <span className="whitespace-nowrap font-mono text-sm">{code}</span> : null;
}

/** The small preview of a photo saved on the phone, so the agent knows it was taken. */
export function PhotoPreview({ outbox, photoItemId, label }: { outbox: Outbox | null; photoItemId: string | null; label: string }) {
  const [url, setUrl] = useState<{ id: string; url: string } | null>(null);
  useEffect(() => {
    if (!outbox || !photoItemId) return;
    let stop = false;
    let made: string | null = null;
    void outbox.getThumbnail(photoItemId).then((bytes) => {
      if (stop || !bytes) return;
      made = URL.createObjectURL(new Blob([bytes], { type: "image/jpeg" }));
      setUrl({ id: photoItemId, url: made });
    });
    return () => {
      stop = true;
      if (made) URL.revokeObjectURL(made);
    };
  }, [outbox, photoItemId]);
  const shown = url && url.id === photoItemId ? url.url : null;
  return (
    <div className="flex items-center gap-3 rounded-[14px] border border-line bg-surface p-3">
      {shown ? (
        // eslint-disable-next-line @next/next/no-img-element -- a local blob preview, not a site image
        <img src={shown} alt={`Photo of the ${label} result sheet`} className="h-24 w-[72px] rounded-lg object-cover" />
      ) : (
        <div className="flex h-24 w-[72px] items-center justify-center rounded-lg bg-surface-sunken text-center text-xs text-ink-muted">
          Photo
        </div>
      )}
      <div className="flex flex-col gap-0.5">
        <span className="text-[15px] font-bold">Photo saved on the phone</span>
        <span className="text-[13px] text-ink-muted">The original is kept exactly as taken, with its time.</span>
      </div>
    </div>
  );
}
