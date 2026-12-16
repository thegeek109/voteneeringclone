"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { AgentShell } from "@/components/agent-shell";
import { buttonClass, Notice } from "@/components/ui";
import { formatCount } from "@/lib/format/number";
import { nextForm, onlyForm, sheetForm, sheetName } from "@/lib/election-day/day";
import { useElectionDay } from "@/lib/election-day/use-election-day";
import { AgentReported, DayNotices, daySubtitle, StatusBadge, useSignInGuard } from "./form-parts";

/**
 * "Today's forms": one EC8A per election on the day, each with its status in
 * words. A coalition agent sees their collation sheets (EC8B / EC8C) the same way.
 */
export function FormsView() {
  const state = useElectionDay();
  useSignInGuard(state.signedOut);
  const router = useRouter();
  const next = nextForm(state.forms);
  const { progress } = state;
  // One election today: nothing to choose between, straight to its form.
  const only = state.checkedIn ? onlyForm(state.forms) : null;
  useEffect(() => {
    if (only) router.replace(only.href);
  }, [only, router]);

  return (
    <AgentShell
      subtitle={daySubtitle(state)}
      test={Boolean(state.day?.elections.some((e) => e.is_test))}
      headerExtra={
        <div className="flex flex-col gap-1">
          <span className="text-[13px] text-on-navy-muted">Election day</span>
          <h1 className="text-2xl font-bold leading-tight tracking-[-0.5px]">Today&apos;s forms</h1>
        </div>
      }
      footer={
        <>
          {!state.checkedIn && state.day && state.day.elections.length > 0 ? (
            <Link href="/agent" className={buttonClass("primary", "agent")}>
              Check in first
            </Link>
          ) : next ? (
            <Link href={next.href} className={buttonClass("primary", "agent")}>
              {next.hasDraft ? "Continue" : "Next form"}: {next.title}
            </Link>
          ) : null}
          <Link href="/agent" className={buttonClass("secondary", "agent")}>
            {state.coalition ? `Back to my ${state.day?.collation?.level === "lga" ? "local government" : "ward"}` : "Back to my polling unit"}
          </Link>
        </>
      }
    >
      <DayNotices state={state} />
      {state.loading ? (
        <p role="status" className="text-[15px] text-ink-muted">
          Loading today&apos;s forms…
        </p>
      ) : null}

      {state.day && state.day.elections.length === 0 ? (
        <Notice tone="info">
          <strong>No forms for you today.</strong>{" "}
          {state.coalition
            ? `Your ${state.day?.collation?.level === "lga" ? "local government" : "ward"} has no ${sheetForm(state.day)} to send on this day.`
            : "Your polling unit has no election on this day."}{" "}
          If you think it
          should, call the situation room.
        </Notice>
      ) : null}

      {state.day && state.forms.length > 0 ? (
        <>
          {!state.checkedIn ? (
            <Notice tone="warning">
              <strong>You have not checked in yet.</strong> Press &quot;I have arrived&quot; on the home screen when you
              are at your polling unit.
            </Notice>
          ) : null}

          <section aria-label="Progress" className="flex flex-col gap-1">
            <p className="font-mono text-[28px] font-bold leading-none">{progress.text}</p>
            <p className="text-sm text-ink-secondary">
              One {sheetName(state.day)} for each election today.
              {progress.onPhone > 0
                ? ` ${formatCount(progress.onPhone)} saved on the phone, waiting to send.`
                : ""}
            </p>
          </section>

          <ul className="flex flex-col gap-2.5" aria-label="Forms">
            {state.forms.map((f, i) => (
              <li key={f.election.id}>
                <Link
                  href={f.href}
                  className="flex min-h-16 items-center justify-between gap-3 rounded-[14px] border-[1.5px] border-line bg-surface px-4 py-3"
                >
                  <span className="flex min-w-0 flex-col gap-1">
                    <span className="text-xs font-bold uppercase tracking-[0.5px] text-ink-muted">
                      Form {i + 1} of {state.forms.length} · {sheetForm(state.day)}
                    </span>
                    <span className="text-[17px] font-bold leading-tight">{f.title}</span>
                    {f.problem ? <span className="text-[13px] text-alert-fg">{f.problem}</span> : null}
                  </span>
                  <span className="flex shrink-0 flex-col items-end gap-1.5">
                    <StatusBadge form={f} />
                    <span className="text-[13px] font-semibold text-brand">{f.hasDraft ? "Continue" : f.sent || f.onPhone ? "View" : "Start"}</span>
                  </span>
                </Link>
              </li>
            ))}
          </ul>

          {state.snapshot.lastError && !state.sample ? <Notice tone="info">{state.snapshot.lastError}</Notice> : null}
          {!next ? (
            <Notice tone="ok">
              Every form for today is finished. Keep the paper sheets safe; a reviewer may call you.
            </Notice>
          ) : null}
          <AgentReported form={sheetForm(state.day)} />
        </>
      ) : null}
    </AgentShell>
  );
}
