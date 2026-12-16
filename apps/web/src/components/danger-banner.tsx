"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { CallLink } from "@/components/agent-call";
import { TestBadge } from "@/components/test-election";
import { api } from "@/lib/api/client";
import { alertLine, incidentsHref, newAlertIds, type DangerAlerts } from "@/lib/incidents/incidents";

const SOUND_KEY = "room-danger-sound";
const SOUND_EVENT = "room-danger-sound-change";
const POLL_MS = 10_000;
const REPEAT_MS = 60_000;

/** One audio output for the page, made on a press (browsers refuse sound before one). */
let output: AudioContext | null = null;

function wakeAudio(): AudioContext | null {
  if (typeof window === "undefined" || typeof window.AudioContext === "undefined") return null;
  output ??= new window.AudioContext();
  void output.resume();
  return output;
}

function soundWanted(): boolean {
  try {
    return window.sessionStorage.getItem(SOUND_KEY) === "on";
  } catch {
    return false;
  }
}

/** Three short tones. Browsers only play sound after a press on the page, hence the button. */
function beep(ctx: AudioContext): void {
  const start = ctx.currentTime;
  for (let n = 0; n < 3; n++) {
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "square";
    osc.frequency.value = 880;
    gain.gain.setValueAtTime(0.0001, start + n * 0.35);
    gain.gain.exponentialRampToValueAtTime(0.25, start + n * 0.35 + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, start + n * 0.35 + 0.25);
    osc.connect(gain).connect(ctx.destination);
    osc.start(start + n * 0.35);
    osc.stop(start + n * 0.35 + 0.3);
  }
}

/**
 * Open danger alerts in the reader's scope, on every room page (spec 8.3).
 * Each stays until a named person presses "I am handling this". The alarm
 * sound is turned on once per browser session.
 */
function useSound(): [boolean, () => void] {
  const [sound, setSound] = useState(false);
  useEffect(() => {
    const read = () => setSound(soundWanted());
    read();
    window.addEventListener(SOUND_EVENT, read);
    return () => window.removeEventListener(SOUND_EVENT, read);
  }, []);
  // A session that turned the sound on earlier: the first press anywhere wakes the audio.
  useEffect(() => {
    if (!sound || output) return;
    const wake = () => void wakeAudio();
    window.addEventListener("pointerdown", wake, { once: true });
    return () => window.removeEventListener("pointerdown", wake);
  }, [sound]);
  const toggle = () => {
    const next = !soundWanted();
    try {
      window.sessionStorage.setItem(SOUND_KEY, next ? "on" : "off");
    } catch {
      // Not remembered after this page.
    }
    if (next) {
      const ctx = wakeAudio();
      if (ctx) beep(ctx); // so the person hears what it sounds like
    }
    setSound(next);
    window.dispatchEvent(new Event(SOUND_EVENT));
  };
  return [sound, toggle];
}

/** "Turn on alarm sound": once per browser session, on this computer. */
export function DangerSoundToggle() {
  const [sound, toggle] = useSound();
  return (
    <div className="flex flex-wrap items-center gap-3 text-[13px]">
      <button
        type="button"
        aria-pressed={sound}
        onClick={toggle}
        className="inline-flex min-h-11 items-center rounded-[10px] border-[1.5px] border-line bg-surface px-3 font-bold text-ink"
      >
        {sound ? "Alarm sound on · turn off" : "Turn on alarm sound"}
      </button>
      <span className="text-ink-muted">
        {sound
          ? "A new danger alert sounds on this computer, and again every minute until someone takes it."
          : "Danger alerts make no sound on this computer until you turn it on."}
      </span>
    </div>
  );
}

export function DangerBanner({ onCount }: { onCount?: (n: number) => void }) {
  const [alerts, setAlerts] = useState<DangerAlerts | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const seen = useRef<string[] | null>(null);
  const lastBeep = useRef(0);
  const countRef = useRef(onCount);
  useEffect(() => {
    countRef.current = onCount;
  }, [onCount]);

  useEffect(() => {
    let stop = false;
    const load = () =>
      api<DangerAlerts>("/incidents/alerts").then(
        (got) => {
          if (stop) return;
          // The first load is what was already there: only alerts that arrive later sound.
          const fresh = seen.current === null ? [] : newAlertIds(seen.current, got.items);
          const first = seen.current === null;
          seen.current = got.items.map((a) => a.id);
          if (first) lastBeep.current = Date.now();
          // A new alert sounds at once; while any stays untaken, again every minute.
          const due = fresh.length > 0 || (got.items.length > 0 && Date.now() - lastBeep.current >= REPEAT_MS);
          if (due && seen.current !== null && soundWanted() && output) {
            beep(output);
            lastBeep.current = Date.now();
          }
          setAlerts(got);
          countRef.current?.(got.total);
        },
        () => undefined, // Keep the last banner; the next poll tries again.
      );
    void load();
    const t = setInterval(load, POLL_MS);
    return () => {
      stop = true;
      clearInterval(t);
    };
  }, [tick]);

  async function take(id: string) {
    setBusy(id);
    setError(null);
    try {
      await api(`/incidents/${id}/take`, { method: "POST", json: {} });
      setTick((t) => t + 1);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  }

  const items = alerts?.items ?? [];
  if (items.length === 0) {
    return null;
  }
  return (
    <section aria-label="Danger alerts" className="flex flex-col gap-2">
      {items.map((a) => (
        <div key={a.id} role="alert" className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl bg-alert px-4 py-3 text-white">
          <div className="flex min-w-0 flex-1 flex-col gap-0.5">
            <span className="flex items-center gap-2 text-[13px] font-extrabold tracking-[1px]">
              DANGER ALERT {a.is_test ? <TestBadge onDark /> : null}
            </span>
            <span className="text-[15px] font-semibold">{alertLine(a)}</span>
          </div>
          <div className="flex flex-wrap gap-2">
            {a.agent_phone ? (
              <CallLink
                agent={{ id: a.agent_id, name: a.agent, phone: a.agent_phone, where: a.place }}
                className="border-[1.5px] border-white bg-transparent text-white"
              >
                Call agent
              </CallLink>
            ) : null}
            {a.can_act ? (
              <button
                type="button"
                disabled={busy === a.id}
                onClick={() => void take(a.id)}
                className="inline-flex min-h-11 items-center rounded-[10px] bg-white px-4 text-[14px] font-extrabold text-alert disabled:opacity-60"
              >
                {busy === a.id ? "Saving…" : "I am handling this"}
              </button>
            ) : null}
            <Link
              href={incidentsHref({ show: "critical", id: a.id })}
              className="inline-flex min-h-11 items-center rounded-[10px] px-2 text-[14px] font-bold text-white underline underline-offset-2"
            >
              Open
            </Link>
          </div>
        </div>
      ))}
      <div className="flex flex-wrap items-center gap-3">
        <DangerSoundToggle />
        {error ? <span role="alert" className="font-bold text-alert-fg">{error}</span> : null}
      </div>
    </section>
  );
}
