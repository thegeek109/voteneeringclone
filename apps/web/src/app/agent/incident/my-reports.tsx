"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { categoryLabel, DANGER_LABEL, phoneStatus, type MyIncident } from "@/lib/incidents/incidents";
import type { ItemView } from "@/lib/outbox/outbox";

/** The agent's reports on the server (how the room is handling them); kept fresh while the screen is open. */
export function useMyIncidents(enabled: boolean, everyMs = 20_000): MyIncident[] {
  const [mine, setMine] = useState<MyIncident[]>([]);
  useEffect(() => {
    if (!enabled) return;
    let stop = false;
    const load = () =>
      api<MyIncident[]>("/me/incidents").then(
        (got) => { if (!stop) setMine(got); },
        () => undefined, // Offline: the phone's own list still shows.
      );
    void load();
    const t = setInterval(load, everyMs);
    return () => {
      stop = true;
      clearInterval(t);
    };
  }, [enabled, everyMs]);
  return mine;
}

/** "Your reports today": each with Sent / Waiting to send and, once sent, what the room is doing. */
export function MyReports({ items, server, onRetry }: { items: ItemView[]; server: MyIncident[]; onRetry: (id: string) => void }) {
  const reports = items.filter((i) => i.kind === "incident").slice().reverse();
  if (reports.length === 0) return null;
  const byRef = new Map(server.map((s) => [s.ref, s]));
  return (
    <section aria-label="Your reports" className="flex flex-col gap-2">
      <h2 className="text-[15px] font-bold">Your reports</h2>
      <ul className="flex flex-col gap-2">
        {reports.map((r) => {
          const st = phoneStatus(r);
          const there = r.incident?.ref ? byRef.get(r.incident.ref) : undefined;
          const photos = items.filter((p) => p.incidentItemId === r.id);
          const photosWaiting = photos.filter((p) => p.status !== "received").length;
          return (
            <li key={r.id} className="flex flex-col gap-1 rounded-xl border border-line bg-surface px-3.5 py-3">
              <div className="flex items-baseline justify-between gap-3">
                <span className="text-[15px] font-semibold">
                  {r.incident?.kind === "danger" ? DANGER_LABEL : categoryLabel(r.incident?.category ?? null)}
                </span>
                <span
                  className={cn(
                    "whitespace-nowrap rounded-full px-2.5 py-0.5 text-[13px] font-bold",
                    st.tone === "ok" ? "bg-st-ok-bg text-st-ok-fg" : st.tone === "error" ? "bg-alert-bg text-alert-fg" : "bg-st-wait-bg text-st-wait-fg",
                  )}
                >
                  {st.label}
                </span>
              </div>
              <span className="text-[13px] text-ink-muted">
                <span className="font-mono">
                  {new Date(r.createdAt).toLocaleTimeString("en-NG", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Africa/Lagos" })}
                </span>
                {r.incident?.ref ? <> · <span className="font-mono">{r.incident.ref}</span></> : null}
                {photos.length ? ` · ${photos.length} photo${photos.length > 1 ? "s" : ""}${photosWaiting ? `, ${photosWaiting} waiting to send` : ""}` : ""}
              </span>
              {there ? <span className="text-[13px] text-ink-secondary">{there.text}</span> : null}
              {r.error ? <span className="text-[13px] text-alert-fg">{r.error}</span> : null}
              {r.needsRetry ? (
                <button type="button" onClick={() => onRetry(r.id)} className="min-h-11 w-fit text-[14px] font-bold text-brand underline">
                  Try again
                </button>
              ) : null}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
