"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { AgentShell } from "@/components/agent-shell";
import { useRoomPhone } from "@/components/call-room";
import { Button, buttonClass, Notice } from "@/components/ui";
import { currentPosition } from "@/lib/agent/position";
import { useElectionDay } from "@/lib/election-day/use-election-day";
import { roomPhoneLink } from "@/lib/format/phone";
import { EMERGENCY_NUMBER, HOLD_MS, holdText, phoneStatus, positionText } from "@/lib/incidents/incidents";
import { OutboxError } from "@/lib/outbox/outbox";
import type { Position } from "@/lib/outbox/types";
import { daySubtitle, useSignInGuard } from "../forms/form-parts";
import { useMyIncidents } from "../incident/my-reports";

type Step = "hold" | "confirm" | "sent";

/**
 * "I am in danger" (spec 8.3): hold for about 2 seconds, then confirm. The
 * alert is saved on the phone and sent before anything else, with the place,
 * the last position found and the time. Not a replacement for 112.
 */
export function DangerView() {
  // Opts out of prerendering: what the phone has saved differs from the server's copy.
  useSearchParams();
  const day = useElectionDay();
  useSignInGuard(day.signedOut);
  const roomPhone = useRoomPhone();
  const [step, setStep] = useState<Step>("hold");
  const [held, setHeld] = useState<number | null>(null);
  const [position, setPosition] = useState<Position | null>(null);
  const [looking, setLooking] = useState(true);
  const [problem, setProblem] = useState<string | null>(null);
  const [itemId, setItemId] = useState<string | null>(null);
  const started = useRef<number | null>(null);
  const frame = useRef<number | null>(null);
  const mine = useMyIncidents(step === "sent", 10_000);

  // Look for the position as soon as the screen opens, so it is ready when the alert goes.
  useEffect(() => {
    let stop = false;
    void currentPosition(15_000).then((p) => {
      if (stop) return;
      setPosition(p);
      setLooking(false);
    });
    return () => {
      stop = true;
    };
  }, []);

  useEffect(() => () => { if (frame.current !== null) cancelAnimationFrame(frame.current); }, []);

  const holding = useRef(false);

  function tick(now: number) {
    if (!holding.current) return;
    started.current ??= now;
    const ms = now - started.current;
    setHeld(ms);
    if (ms >= HOLD_MS) {
      holding.current = false;
      started.current = null;
      setHeld(null);
      setStep("confirm");
      if (typeof navigator !== "undefined" && "vibrate" in navigator) navigator.vibrate?.(200);
      return;
    }
    frame.current = requestAnimationFrame(tick);
  }

  function press() {
    if (holding.current) return;
    holding.current = true;
    started.current = null;
    setHeld(0);
    frame.current = requestAnimationFrame(tick);
  }

  function release() {
    holding.current = false;
    started.current = null;
    setHeld(null);
    if (frame.current !== null) cancelAnimationFrame(frame.current);
  }

  async function sendAlert() {
    if (!day.outbox) return;
    setProblem(null);
    try {
      const item = await day.outbox.addIncident({
        kind: "danger",
        position,
        electionId: day.ownElectionId,
      });
      setItemId(item.id);
      setStep("sent");
    } catch (e) {
      setProblem(e instanceof OutboxError ? e.message : "The phone could not save the alert. Call the situation room.");
    }
  }

  const setUp = day.outbox?.election(day.ownElectionId) ?? null;
  const placeCode = setUp?.collation?.code ?? setUp?.polling_unit?.code ?? null;
  const placeLabel = setUp?.collation ? (setUp.collation.level === "lga" ? "Local government" : "Ward") : "Polling unit";
  const onDay = Boolean(day.day && day.day.elections.length > 0);
  const room = roomPhoneLink(roomPhone);
  const pct = held === null ? 0 : Math.min(100, Math.round((held / HOLD_MS) * 100));
  const item = itemId ? day.snapshot.items.find((i) => i.id === itemId) ?? null : null;
  const there = item?.incident?.ref ? mine.find((m) => m.ref === item.incident!.ref) : undefined;
  const lagos = (ms: number) => new Date(ms).toLocaleTimeString("en-NG", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Africa/Lagos" });

  const callButtons = (
    <>
      {room ? (
        <a href={room.href} className={buttonClass("primary", "agent")}>Call the situation room</a>
      ) : null}
      <a href={`tel:${EMERGENCY_NUMBER}`} className={buttonClass("secondary", "agent")}>
        Call {EMERGENCY_NUMBER} (emergency services)
      </a>
    </>
  );

  return (
    <AgentShell
      subtitle={daySubtitle(day)}
      test={Boolean(day.day?.elections.some((e) => e.is_test))}
      footer={step === "sent" ? callButtons : undefined}
    >
      {step !== "sent" ? (
        <Link href="/agent" className="-mt-2 inline-flex min-h-11 w-fit items-center gap-1.5 text-[15px] font-semibold text-brand no-underline">
          <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M15 5l-7 7 7 7" /></svg>
          Home
        </Link>
      ) : null}

      {step === "hold" ? (
        <>
          <h1 className="text-[26px] font-extrabold leading-tight tracking-[-0.6px]">I am in danger</h1>
          <p className="text-[15px] leading-snug text-ink-secondary">
            Hold the button for 2 seconds. The situation room gets your name, {placeLabel.toLowerCase()} and where your
            phone is, straight away.
          </p>
          {!day.loading && !onDay ? (
            <Notice tone="warning">The danger alert works on your election day. Before then, call the situation room or {EMERGENCY_NUMBER}.</Notice>
          ) : null}
          <button
            type="button"
            disabled={!onDay || !day.outbox}
            onPointerDown={(e) => { e.preventDefault(); press(); }}
            onPointerUp={release}
            onPointerLeave={release}
            onPointerCancel={release}
            onContextMenu={(e) => e.preventDefault()}
            onKeyDown={(e) => { if ((e.key === " " || e.key === "Enter") && !e.repeat) press(); }}
            onKeyUp={release}
            aria-describedby="hold-how"
            className="relative flex h-24 w-full touch-none select-none items-center justify-center overflow-hidden rounded-2xl border-2 border-alert bg-alert-bg disabled:opacity-60"
          >
            <span aria-hidden="true" className="absolute inset-y-0 left-0 bg-alert" style={{ width: `${pct}%` }} />
            <span
              role="progressbar"
              aria-label="Hold to send"
              aria-valuenow={pct}
              aria-valuemin={0}
              aria-valuemax={100}
              className={held === null ? "relative text-[20px] font-extrabold text-alert-fg" : "relative text-[20px] font-extrabold text-white"}
            >
              {holdText(held) ?? "Press and hold"}
            </span>
          </button>
          <span id="hold-how" className="sr-only">Press and hold for 2 seconds, then confirm.</span>
          <Link href="/agent" className={buttonClass("secondary", "agent")}>Cancel — I pressed by mistake</Link>
        </>
      ) : null}

      {step === "confirm" ? (
        <>
          <h1 className="text-[26px] font-extrabold leading-tight tracking-[-0.6px]">Send the danger alert?</h1>
          <p className="text-[15px] leading-snug text-ink-secondary">
            The situation room will see it at once, with an alarm, until someone takes it.
          </p>
          <button
            type="button"
            onClick={() => void sendAlert()}
            className="inline-flex h-14 w-full items-center justify-center rounded-xl bg-alert px-5 text-[17px] font-bold text-white"
          >
            Yes, send the alert
          </button>
          <Button variant="secondary" size="agent" onClick={() => setStep("hold")}>No, go back</Button>
        </>
      ) : null}

      {step === "sent" ? (
        <>
          <div role="status" className="flex flex-col gap-1.5 rounded-2xl bg-alert px-4 py-4 text-white">
            <span className="text-[13px] font-bold tracking-[1px]">ALERT {item && item.status === "received" ? "SENT" : "SAVED"}</span>
            <span className="text-[22px] font-extrabold leading-tight">
              {item && item.status === "received" ? "The situation room has your alert" : "Your alert will be sent as soon as there is a network"}
            </span>
            <span className="text-[15px]">Move to a safe place if you can. Keep your phone on.</span>
          </div>
          <section aria-label="What has happened" className="flex flex-col rounded-[14px] border border-line bg-surface px-4 py-1.5">
            <StepRow done={item?.status === "received"} label={item ? (phoneStatus(item).label === "Sent" ? "Alert sent" : "Alert waiting to send") : "Alert saved"} at={item ? lagos(item.receivedAt ?? item.createdAt) : null} />
            <StepRow done={there?.status === "handling" || there?.status === "resolved"} label={there && there.status !== "open" ? there.text : "Someone has taken it"} at={there && there.status !== "open" ? null : "waiting"} />
          </section>
        </>
      ) : null}

      {step !== "sent" ? (
        <section aria-label="What is sent" className="flex flex-col rounded-[14px] border border-line bg-surface px-4 py-1.5">
          <Row label={placeLabel} value={placeCode ?? "—"} mono />
          <Row label="Position" value={positionText(position, looking)} />
          <Row label="No network?" value="Sent as soon as you are back online" />
        </section>
      ) : null}

      {problem ? <Notice tone="error">{problem}</Notice> : null}
      {day.sample ? <Notice tone="info"><strong>Sample day.</strong> The alert stays on this phone and is not sent.</Notice> : null}
      <p className="rounded-xl bg-alert-bg px-3.5 py-3 text-[14px] leading-snug text-alert-fg">
        <strong>This does not call the police.</strong> It is not a replacement for the police or emergency services.
        If you are in immediate danger, call {EMERGENCY_NUMBER} yourself as well.
      </p>
      {step !== "sent" ? <div className="flex flex-col gap-2.5">{callButtons}</div> : null}
    </AgentShell>
  );
}

function Row({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-3 border-t border-line-soft py-2.5 first:border-t-0">
      <span className="text-[14px] text-ink-muted">{label}</span>
      <span className={mono ? "font-mono text-[15px] font-semibold" : "text-right text-[15px] font-semibold"}>{value}</span>
    </div>
  );
}

function StepRow({ done, label, at }: { done: boolean; label: string; at: string | null }) {
  return (
    <div className="flex items-baseline gap-3 border-t border-line-soft py-2.5 first:border-t-0">
      <span aria-hidden="true" className={done ? "font-bold text-st-ok-fg" : "font-bold text-ink-muted"}>{done ? "✓" : "…"}</span>
      <span className="flex-1 text-[15px] font-semibold">{label}</span>
      {at ? <span className="font-mono text-[13px] text-ink-muted">{at}</span> : null}
    </div>
  );
}
