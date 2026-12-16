"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { AgentShell } from "@/components/agent-shell";
import { Button, buttonClass, Notice } from "@/components/ui";
import { electionHeading, formLabel, formPath, FORMS_PATH, nextForm, sheetForm } from "@/lib/election-day/day";
import { useElectionDay } from "@/lib/election-day/use-election-day";
import { formatDateTimeLagos } from "@/lib/format/datetime";
import { MESSAGES } from "@/lib/outbox/outbox";
import { AgentReported, DayNotices, daySubtitle, ElectionTabs, sheetKicker, StatusBadge, useSignInGuard } from "../form-parts";

const STEPS = ["Saved on phone", "Sending", "Received"] as const;

/** After Send, or tapping a finished form: where it is, in words, and back to the list. */
/**
 * One screen per form: keyed by its address, so moving to another election's
 * form (after a send, or a tab) starts clean instead of keeping the last
 * form's photo, figures or draft (the app keeps visited pages alive).
 */
export function SentView() {
  const params = useSearchParams();
  return <SentViewScreen key={(params.get("election") ?? "") + "|" + (params.get("item") ?? "")} />;
}

function SentViewScreen() {
  const params = useSearchParams();
  const electionId = params.get("election") ?? "";
  const itemId = params.get("item");
  const state = useElectionDay();
  useSignInGuard(state.signedOut);
  const form = state.forms.find((f) => f.election.id === electionId) ?? null;
  const item =
    state.snapshot.items.find((i) => i.id === itemId) ??
    [...state.snapshot.items]
      .reverse()
      .find((i) => i.electionId === electionId && (i.kind === "result" || i.kind === "correction") && i.status !== "draft") ??
    null;
  const label = formLabel(form, state.outbox?.election(electionId));
  const heading = form ? electionHeading(form.election) : label;
  const next = nextForm(state.forms);
  const reached = item ? (item.status === "received" ? 3 : item.status === "sending" ? 2 : 1) : form?.sent ? 3 : 0;
  const isSample = item?.waitingFor === MESSAGES.sample;

  return (
    <AgentShell
      subtitle={daySubtitle(state)}
      test={Boolean(form?.election.is_test)}
      headerExtra={
        <div className="flex flex-col gap-1">
          <span className="text-[13px] text-on-navy-muted">{item?.kind === "correction" ? "Correction · " : ""}{sheetKicker(state)}</span>
          <h1 className="text-2xl font-bold leading-tight tracking-[-0.5px]">{heading}</h1>
        </div>
      }
      footer={
        <>
          <Link href={FORMS_PATH} className={buttonClass("primary", "agent")}>
            Back to today&apos;s forms
          </Link>
          {form?.sent && !form.onPhone ? (
            <Link href={formPath("capture", electionId, { correct: "1" })} className={buttonClass("secondary", "agent")}>
              Send a correction
            </Link>
          ) : null}
        </>
      }
    >
      <DayNotices state={state} />
      <ElectionTabs forms={state.forms} current={electionId} />
      {!state.loading && !form ? <Notice tone="error">This form is not on today&apos;s list.</Notice> : null}

      {form ? (
        <>
          <section aria-label="Status" className="flex flex-col gap-2">
            <p className="text-[13px] font-bold uppercase tracking-[0.6px] text-ink-muted">Status</p>
            <StatusBadge form={form} className="self-start px-3.5 py-1.5 text-[15px]" />
            <p className="text-[15px] leading-snug">
              {isSample
                ? "Sample form: kept on this phone, never sent."
                : form.onPhone
                  ? "Saved on your phone. It sends by itself when there is a connection. You can carry on with the next form."
                  : form.sent
                    ? `The situation room has your ${label} result.`
                    : `Nothing has been sent for the ${label} form yet.`}
            </p>
          </section>

          {item ? (
            <ol aria-label="Progress" className="flex flex-col gap-1.5 rounded-[14px] border border-line bg-surface px-4 py-3">
              {STEPS.map((step, i) => (
                <li key={step} className="flex items-center justify-between text-[15px]">
                  <span className={i < reached ? "font-bold" : "text-ink-muted"}>
                    {i < reached ? "Done: " : "Not yet: "}
                    {step}
                  </span>
                  {step === "Received" && item.receivedAt ? (
                    <span className="font-mono text-[13px]">{formatDateTimeLagos(new Date(item.receivedAt).toISOString())}</span>
                  ) : null}
                </li>
              ))}
            </ol>
          ) : null}

          {form.versionNumber ? (
            <p className="text-sm text-ink-secondary">
              Version <span className="font-mono font-semibold">{form.versionNumber}</span>
              {form.versionNumber > 1 ? " (a correction; earlier versions stay on record)" : ""}
            </p>
          ) : null}

          {form.clockAhead ? (
            <Notice tone="error">
              <p>{form.problem}</p>
              <Link href={formPath("capture", form.election.id)} className={`${buttonClass("primary", "agent")} mt-2`}>
                Take the photo again
              </Link>
            </Notice>
          ) : item?.needsRetry ? (
            <Notice tone="error">
              <p>{item.error ?? "The situation room did not accept this."}</p>
              <Button variant="secondary" size="agent" className="mt-2 bg-surface" onClick={() => void state.outbox?.retry(item.id)}>
                Try again
              </Button>
            </Notice>
          ) : item?.waitingFor && !isSample ? (
            <Notice tone="info">{item.waitingFor}</Notice>
          ) : null}

          <p className="font-mono text-[15px] font-bold">{state.progress.text}</p>
          {next ? (
            <p className="text-sm text-ink-secondary">
              Next: the <strong>{next.title}</strong> form.
            </p>
          ) : null}
          <p className="text-sm leading-snug text-ink-secondary">
            A reviewer may compare it with your photo. If they have a question, they will call you. Keep the paper sheet
            safe.
          </p>
          <AgentReported form={sheetForm(state.day)} />
        </>
      ) : null}
    </AgentShell>
  );
}
