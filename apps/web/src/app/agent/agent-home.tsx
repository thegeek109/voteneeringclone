"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { AgentShell } from "@/components/agent-shell";
import { CallRoom, useRoomPhone } from "@/components/call-room";
import { IncidentLinks } from "@/components/incident-links";
import { daySubtitle, ElectionTabs } from "@/app/agent/forms/form-parts";
import { Button, buttonClass, Notice } from "@/components/ui";
import { currentPosition } from "@/lib/agent/position";
import { api, ApiError, isSignedOut } from "@/lib/api/client";
import { useSignOut } from "@/lib/api/sign-out";
import type { Me, MyAssignment } from "@/lib/api/types";
import { AGENT_LOGIN } from "@/lib/auth/routes";
import { electionHeading, FORMS_PATH, onlyForm, TAP_LABEL, tapOnPhone, todaysForms } from "@/lib/election-day/day";
import type { StatusTapKind } from "@/lib/outbox/types";
import { useElectionDay } from "@/lib/election-day/use-election-day";
import { formatCount } from "@/lib/format/number";
import { OutboxError } from "@/lib/outbox/outbox";
import { areaName } from "@/lib/format/area";
import { COALITION_PATH, isCoalitionAgent, type CoalitionHome as CoalitionHomeData } from "@/lib/election-day/coalition";
import { CoalitionHome } from "./coalition-home";

type State =
  | { kind: "loading" }
  | { kind: "ready"; me: Me; assignment: MyAssignment | null; notListed: string | null }
  | { kind: "coalition"; me: Me; home: CoalitionHomeData }
  | { kind: "error"; message: string };

/** "My polling unit": who the agent is and which PU they cover. */
export function AgentHome() {
  const router = useRouter();
  const roomPhone = useRoomPhone();
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const me = await api<Me>("/auth/me");
        if (me.role !== "agent") {
          router.replace("/room");
          return;
        }
        // Ward and local government coalition agents have their own home.
        if (isCoalitionAgent(me)) {
          const home = await api<CoalitionHomeData>(COALITION_PATH);
          if (!cancelled) setState({ kind: "coalition", me, home });
          return;
        }
        let assignment: MyAssignment | null = null;
        // The server says why there is none: not on this election day's list,
        // not on the next day's, or no polling unit at all.
        let notListed: string | null = null;
        try {
          assignment = await api<MyAssignment>("/me/assignment");
        } catch (e) {
          if (!(e instanceof ApiError && e.status === 404)) throw e;
          notListed = e.message;
        }
        if (!cancelled) setState({ kind: "ready", me, assignment, notListed });
      } catch (e) {
        if (isSignedOut(e)) {
          router.replace(AGENT_LOGIN);
          return;
        }
        if (!cancelled) {
          setState({ kind: "error", message: e instanceof Error ? e.message : String(e) });
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [router]);

  const { signOut, signingOut } = useSignOut(AGENT_LOGIN);
  const day = useElectionDay();
  const [arriving, setArriving] = useState(false);
  const [checkInProblem, setCheckInProblem] = useState<string | null>(null);

  const firstName = state.kind === "ready" ? state.me.full_name.split(" ")[0] : "";
  const pu = state.kind === "ready" ? state.assignment?.polling_unit : undefined;
  const electionToday = Boolean(pu && day.day && day.day.elections.length > 0);
  // One election today: no tabs, the home goes straight to its form.
  const only = electionToday ? onlyForm(day.forms) : null;
  const mine = electionToday ? todaysForms(day.forms) : [];
  // The header names the agent's election(s) with the area ("Senate · Plateau North").
  const covers = mine.length
    ? mine.map((f) => electionHeading(f.election))
    : (state.kind === "ready" ? state.assignment?.elections ?? [] : []).map((e) =>
        electionHeading({ type: e.type, label: e.label, short_label: e.short_label, area_name: e.area_name }),
      );

  async function tap(kind: StatusTapKind) {
    if (!day.outbox) return;
    try {
      // On a sample day the tap stays on the phone with the sample check-in.
      await day.outbox.addStatusTap(kind, day.ownElectionId);
    } catch (e) {
      setCheckInProblem(e instanceof OutboxError ? e.message : "The phone could not save this. Try again.");
    }
  }

  async function arrived() {
    if (!day.outbox) return;
    if (day.checkInRefused) {
      // Send the same check-in again (same key); the situation room may have fixed the cause.
      await day.outbox.retry(day.checkInRefused.id);
      return;
    }
    setArriving(true);
    setCheckInProblem(null);
    try {
      const position = await currentPosition(8_000);
      // A sample day's check-in stays on the phone with the sample forms.
      await day.outbox.addCheckIn(position, day.ownElectionId);
    } catch (e) {
      setCheckInProblem(e instanceof OutboxError ? e.message : "The phone could not save the check-in. Try again.");
    } finally {
      setArriving(false);
    }
  }

  if (state.kind === "coalition") {
    return <CoalitionHome me={state.me} home={state.home} day={day} signOut={signOut} signingOut={signingOut} />;
  }

  return (
    <AgentShell
      subtitle={daySubtitle(day)}
      test={Boolean(day.day?.elections.some((e) => e.is_test))}
      headerExtra={
        state.kind === "ready" ? (
          <div className="flex flex-col gap-1">
            <span className="text-[13px] text-on-navy-muted">Hello, {firstName}</span>
            <h1 className="text-2xl font-bold leading-tight tracking-[-0.5px]">
              {pu ? pu.name : "No polling unit yet"}
            </h1>
            {pu && covers.length === 1 ? <span className="text-[15px] font-semibold">{covers[0]}</span> : null}
            {pu && covers.length > 1 ? (
              <span className="text-[14px] text-on-navy-muted">Your elections: {covers.map((c) => c.split(" · ")[0]).join(", ")}</span>
            ) : null}
          </div>
        ) : null
      }
      footer={
        <>
          {electionToday && !day.checkedIn ? (
            <Button size="agent" onClick={() => void arrived()} disabled={arriving || !day.ready}>
              {arriving ? "Finding your position…" : day.checkInRefused ? "Try check-in again" : "I have arrived"}
            </Button>
          ) : null}
          {electionToday && day.checkedIn && only ? (
            <Link href={only.href} className={buttonClass("primary", "agent")}>
              {only.sent || only.onPhone ? `${only.title} result: ${only.label}` : `Send the ${only.title} result`}
            </Link>
          ) : null}
          {electionToday && day.checkedIn && !only ? (
            <Link href={FORMS_PATH} className={buttonClass("primary", "agent")}>
              Today&apos;s forms · {day.progress.text}
            </Link>
          ) : null}
          {state.kind === "ready" ? (
            <p className="text-center text-[13px] text-ink-muted">
              Signed in as <strong className="font-semibold text-ink">{state.me.full_name}</strong>
            </p>
          ) : null}
          <Button variant="secondary" size="agent" onClick={() => void signOut()} disabled={signingOut}>
            {signingOut ? "Signing out…" : "Sign out"}
          </Button>
        </>
      }
    >
      {state.kind === "loading" ? (
        <p className="text-[15px] text-ink-muted" role="status">
          Loading your polling unit…
        </p>
      ) : null}

      {state.kind === "error" ? <Notice tone="error">{state.message}</Notice> : null}

      {state.kind === "ready" && pu ? (
        <>
          <section
            aria-label="Your polling unit"
            className="grid grid-cols-2 gap-x-4 gap-y-3 rounded-[14px] border border-line bg-surface px-4 py-3.5"
          >
            <Detail label="PU code" value={pu.code} mono />
            <Detail label="Registered voters" value={formatCount(pu.registered_voters)} mono />
            <Detail label="Ward" value={areaName(pu.ward_name)} />
            <Detail label="LGA" value={areaName(pu.lga_name)} />
            {state.assignment?.election_day_label ? (
              <div className="col-span-2">
                <Detail
                  label={state.assignment.in_progress ? "Election day (today)" : "Your next election day"}
                  value={state.assignment.election_day_label}
                />
              </div>
            ) : null}
          </section>
          {electionToday && day.sample ? (
            <Notice tone="info">
              <strong>Sample election day.</strong> The election-day service is not switched on yet: the check-in and
              forms are kept on this phone and never sent.
            </Notice>
          ) : null}
          {electionToday && !day.checkedIn ? (
            <section aria-label="Check in" className="flex flex-col gap-1.5">
              <h2 className="text-lg font-bold">Check in at your polling unit</h2>
              <p className="text-[15px] leading-snug text-ink-secondary">
                Press &quot;I have arrived&quot; when you are at the polling unit. We record the time and where your
                phone is. If you are a little way off you can still check in; nothing is blocked.
              </p>
            </section>
          ) : null}
          {electionToday && day.checkedIn ? (
            <Notice tone="ok">
              <strong>You have checked in.</strong>{" "}
              {only
                ? `You are the ${only.title} agent here: one result sheet to send.`
                : `You cover ${mine.length} elections here, one result sheet each: ${mine.map((f) => f.title).join(", ")}.`}
            </Notice>
          ) : null}
          {electionToday && day.checkedIn && !only ? <ElectionTabs forms={day.forms} /> : null}
          {electionToday && day.checkedIn ? (
            <section aria-label="When it happens" className="flex flex-col gap-2">
              <h2 className="text-[15px] font-bold">When it happens, tap once</h2>
              {(["accreditation_started", "voting_started"] as StatusTapKind[]).map((kind) => {
                const done = tapOnPhone(day.snapshot.items, kind);
                return done ? (
                  <p key={kind} className="flex min-h-11 items-center justify-between rounded-xl border border-line bg-surface px-4 text-[15px]">
                    <span className="font-semibold">{TAP_LABEL[kind]}</span>
                    <span className="text-[13px] text-ink-muted">
                      {done.statusLabel} · {new Date(done.createdAt).toLocaleTimeString("en-NG", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Africa/Lagos" })}
                    </span>
                  </p>
                ) : (
                  <Button key={kind} variant="secondary" className="min-h-12 w-full" disabled={!day.outbox} onClick={() => void tap(kind)}>
                    {TAP_LABEL[kind]}
                  </Button>
                );
              })}
            </section>
          ) : null}
          {checkInProblem ? <Notice tone="error">{checkInProblem}</Notice> : null}
          {electionToday ? <IncidentLinks /> : null}
          {electionToday && day.checkInRefused ? (
            <Notice tone="error">
              <strong>The check-in was not accepted.</strong> {day.checkInRefused.error} <CallRoom phone={roomPhone} />
            </Notice>
          ) : null}
          {!electionToday ? (
            <Notice tone="warning">
              <strong>Check-in and sending results open on election day.</strong> You will see them
              here.
            </Notice>
          ) : null}
          <p className="text-sm leading-snug text-ink-secondary">
            Wrong polling unit? <CallRoom phone={roomPhone} />
          </p>
        </>
      ) : null}

      {state.kind === "ready" && !pu ? (
        <Notice tone="warning">
          <strong>{notListedText(state.notListed)}</strong> <CallRoom phone={roomPhone} />
        </Notice>
      ) : null}
    </AgentShell>
  );
}

/** The server's reason without its closing "Call the situation room." (CallRoom adds it, with the number when set). */
function notListedText(message: string | null): string {
  const text = (message ?? "").replace(/\s*Call the situation room\.?\s*$/, "").trim();
  return text || "You have not been given a polling unit yet.";
}

function Detail({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex flex-col gap-0.5">
      <span className="text-xs text-ink-muted">{label}</span>
      <span className={mono ? "whitespace-nowrap font-mono text-[15px] font-semibold" : "text-[15px] font-semibold"}>
        {value}
      </span>
    </div>
  );
}
