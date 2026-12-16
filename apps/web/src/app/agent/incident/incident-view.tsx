"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { AgentShell } from "@/components/agent-shell";
import { CallRoom, useRoomPhone } from "@/components/call-room";
import { Button, buttonClass, Notice } from "@/components/ui";
import { currentPosition } from "@/lib/agent/position";
import { cn } from "@/lib/cn";
import { useElectionDay } from "@/lib/election-day/use-election-day";
import {
  CATEGORIES,
  categoryLabel,
  MAX_DESCRIPTION,
  SEVERITIES,
} from "@/lib/incidents/incidents";
import { MAX_INCIDENT_PHOTOS, OutboxError } from "@/lib/outbox/outbox";
import { PhotoRefused, type PreparedPhoto } from "@/lib/outbox/photo";
import { DayNotices, daySubtitle, SheetCode, useSignInGuard } from "../forms/form-parts";
import { MyReports, useMyIncidents } from "./my-reports";

/**
 * "Report an incident" (spec 8.3): what happened, how serious, a short
 * description, up to three photos from the phone's camera. Saved on the phone
 * first and sent when there is a network; the time and position go with it.
 */
export function IncidentView() {
  // Opts out of prerendering: what the phone has saved differs from the server's copy.
  useSearchParams();
  const day = useElectionDay();
  useSignInGuard(day.signedOut);
  const roomPhone = useRoomPhone();
  const mine = useMyIncidents(day.outbox !== null);

  const [category, setCategory] = useState<string | null>(null);
  const [severity, setSeverity] = useState<string | null>(null);
  const [description, setDescription] = useState("");
  const [photos, setPhotos] = useState<{ photo: PreparedPhoto; preview: string }[]>([]);
  const [busy, setBusy] = useState<"photo" | "send" | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [sent, setSent] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const [clock, setClock] = useState<number | null>(null);

  useEffect(() => {
    const now = () => setClock(Date.now());
    const first = setTimeout(now, 0);
    const t = setInterval(now, 15_000);
    return () => {
      clearTimeout(first);
      clearInterval(t);
    };
  }, []);
  useEffect(() => () => photos.forEach((p) => URL.revokeObjectURL(p.preview)), [photos]);

  const setUp = day.outbox?.election(day.ownElectionId) ?? null;
  const placeCode = setUp?.collation?.code ?? setUp?.polling_unit?.code ?? null;
  const onDay = Boolean(day.day && day.day.elections.length > 0);
  const canReport = onDay && day.outbox !== null;

  async function onFile(file: File | undefined) {
    if (!file || !day.outbox) return;
    setBusy("photo");
    setProblem(null);
    try {
      const photo = await day.outbox.prepareIncidentPhoto(file, setUp?.id);
      const preview = URL.createObjectURL(new Blob([photo.thumbnail ?? photo.bytes], { type: "image/jpeg" }));
      setPhotos((p) => [...p, { photo, preview }]);
    } catch (e) {
      setProblem(e instanceof PhotoRefused || e instanceof OutboxError ? e.message : "The phone could not keep this photo. Take it again.");
    } finally {
      setBusy(null);
      if (input.current) input.current.value = "";
    }
  }

  async function send() {
    if (!day.outbox) return;
    setBusy("send");
    setProblem(null);
    try {
      const position = await currentPosition(5_000);
      await day.outbox.addIncident({
        kind: "report",
        category,
        severity,
        description,
        position,
        photos: photos.map((p) => p.photo),
        electionId: setUp?.id,
      });
      setSent(categoryLabel(category));
      setCategory(null);
      setSeverity(null);
      setDescription("");
      setPhotos([]);
    } catch (e) {
      setProblem(e instanceof OutboxError ? e.message : "The phone could not save this report. Try again.");
    } finally {
      setBusy(null);
    }
  }

  const time = clock === null ? "" : new Date(clock).toLocaleTimeString("en-NG", {
    hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Africa/Lagos",
  });

  return (
    <AgentShell
      subtitle={daySubtitle(day)}
      test={Boolean(day.day?.elections.some((e) => e.is_test))}
      headerExtra={
        <div className="flex flex-col gap-1">
          <Link href="/agent" className="-ml-1 inline-flex min-h-11 w-fit items-center gap-1.5 text-[15px] font-semibold text-on-navy no-underline">
            <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M15 5l-7 7 7 7" /></svg>
            Home
          </Link>
          <h1 className="text-2xl font-bold leading-tight tracking-[-0.5px]">Report an incident</h1>
          <SheetCode code={placeCode} />
        </div>
      }
      footer={
        sent ? (
          <>
            <Button size="agent" onClick={() => setSent(null)}>Report another incident</Button>
            <Link href="/agent" className={buttonClass("secondary", "agent")}>Back to home</Link>
          </>
        ) : (
          <button
            type="button"
            onClick={() => void send()}
            disabled={!canReport || busy !== null}
            className="inline-flex h-14 w-full items-center justify-center rounded-xl bg-alert px-5 text-[17px] font-bold text-white disabled:cursor-not-allowed disabled:opacity-60"
          >
            {busy === "send" ? "Saving…" : "Send incident report"}
          </button>
        )
      }
    >
      <div className="flex items-start gap-2.5 rounded-xl bg-navy-900 px-3.5 py-3 text-on-navy">
        <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" className="mt-px flex-none"><path d="M12 3l8 3v6c0 4.5-3.4 8-8 9-4.6-1-8-4.5-8-9V6z" /></svg>
        <p className="text-[14px] leading-snug">
          Your safety comes first. If you are in danger, move away, then use{" "}
          <Link href="/agent/danger" className="font-bold text-on-navy underline underline-offset-2">I am in danger</Link>.{" "}
          <span className="[&_a]:text-on-navy"><CallRoom phone={roomPhone} /></span>
        </p>
      </div>
      <DayNotices state={day} />
      {!day.loading && !onDay ? (
        <Notice tone="warning">
          <strong>Incidents can be reported on your election day.</strong> Before then, call the situation room.
        </Notice>
      ) : null}
      {sent ? (
        <Notice tone="ok">
          <strong>{sent}: saved on the phone.</strong> It sends by itself when there is a network. You can see it
          below.
        </Notice>
      ) : null}

      {!sent && canReport ? (
        <>
          <fieldset className="flex flex-col gap-2.5">
            <legend className="pb-2.5 text-[15px] font-bold">What happened?</legend>
            <div className="flex flex-wrap gap-2">
              {CATEGORIES.map((c) => (
                <button
                  key={c.id}
                  type="button"
                  aria-pressed={category === c.id}
                  onClick={() => setCategory(c.id)}
                  className={cn(
                    "min-h-11 rounded-full px-3.5 text-[14px] font-semibold",
                    category === c.id ? "border-2 border-ink bg-ink text-canvas" : "border-[1.5px] border-field-line bg-surface text-ink",
                  )}
                >
                  {c.label}
                </button>
              ))}
            </div>
          </fieldset>

          <fieldset className="flex flex-col">
            <legend className="pb-2.5 text-[15px] font-bold">How serious?</legend>
            <div className="grid grid-cols-3 overflow-hidden rounded-xl border-[1.5px] border-field-line bg-surface">
              {SEVERITIES.map((s, i) => {
                const on = severity === s.id;
                return (
                  <button
                    key={s.id}
                    type="button"
                    aria-pressed={on}
                    onClick={() => setSeverity(s.id)}
                    className={cn(
                      "flex h-[52px] flex-col items-center justify-center gap-px text-[15px] font-bold",
                      i > 0 && "border-l-[1.5px] border-field-line",
                      on && s.id === "low" && "bg-ink text-canvas",
                      on && s.id === "serious" && "bg-st-flag-line text-white",
                      on && s.id === "critical" && "bg-alert text-white",
                    )}
                  >
                    {s.label}
                    <span className="text-[11px] font-medium opacity-90">{s.hint}</span>
                  </button>
                );
              })}
            </div>
          </fieldset>

          <div className="flex flex-col gap-2">
            <label htmlFor="incident-description" className="text-[15px] font-bold">Describe it briefly</label>
            <textarea
              id="incident-description"
              rows={4}
              maxLength={MAX_DESCRIPTION}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Who, what, and what is happening now"
              className="w-full resize-none rounded-xl border-[1.5px] border-field-line bg-surface px-3.5 py-3 text-base leading-snug text-ink"
            />
            <span className="text-[12px] text-ink-muted">
              Time is recorded automatically: <span className="font-mono">{time}</span> · Location attached if the
              phone allows it
            </span>
          </div>

          <div className="flex flex-col gap-2.5">
            <span className="text-[15px] font-bold">
              Photos <span className="font-medium text-ink-muted">(optional, up to {MAX_INCIDENT_PHOTOS})</span>
            </span>
            <div className="grid grid-cols-3 gap-2">
              {photos.map((p, i) => (
                <div key={p.preview} className="relative aspect-square overflow-hidden rounded-[10px] bg-surface-sunken">
                  {/* eslint-disable-next-line @next/next/no-img-element -- a local blob preview */}
                  <img src={p.preview} alt={`Photo ${i + 1}`} className="h-full w-full object-cover" />
                  <button
                    type="button"
                    onClick={() => setPhotos((all) => all.filter((x) => x !== p))}
                    className="absolute right-1 top-1 min-h-11 min-w-11 rounded-md bg-black/60 px-2 text-[12px] font-bold text-white"
                  >
                    Remove
                  </button>
                </div>
              ))}
              {photos.length < MAX_INCIDENT_PHOTOS ? (
                <button
                  type="button"
                  onClick={() => input.current?.click()}
                  disabled={busy !== null}
                  className="flex aspect-square flex-col items-center justify-center gap-1.5 rounded-[10px] border-[1.5px] border-dashed border-field-line bg-surface text-[13px] font-bold text-brand"
                >
                  <svg aria-hidden="true" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M4 8h3l2-3h6l2 3h3v11H4z" /><circle cx="12" cy="13" r="3.5" /></svg>
                  {busy === "photo" ? "Saving…" : "Add photo"}
                </button>
              ) : null}
            </div>
            <span className="text-[12px] text-ink-muted">
              Taken with the phone&apos;s camera just now; the original is kept exactly as taken.
            </span>
          </div>
          <input
            ref={input}
            type="file"
            accept="image/jpeg"
            capture="environment"
            className="sr-only"
            tabIndex={-1}
            aria-hidden="true"
            onChange={(e) => void onFile(e.target.files?.[0])}
          />
        </>
      ) : null}

      {problem ? <Notice tone="error">{problem}</Notice> : null}
      <MyReports items={day.snapshot.items} server={mine} onRetry={(id) => void day.outbox?.retry(id)} />
    </AgentShell>
  );
}
