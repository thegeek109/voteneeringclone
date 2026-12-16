"use client";

import { usePolled } from "@/lib/results/use-summary";
import { QUEUE_PATH, QUEUE_POLL_MS, queueLine, type QueueStatus } from "@/lib/system/queue";

/** One line under the top bar for admins: is the background work keeping up? */
export function QueueLine() {
  const { data } = usePolled<QueueStatus>(QUEUE_PATH, undefined, QUEUE_POLL_MS);
  if (!data) return null;
  const line = queueLine(data);
  return (
    <p
      role="status"
      aria-label="Background jobs"
      className={
        line.tone === "warning"
          ? "m-0 rounded-xl border border-st-flag-line bg-st-flag-bg px-4 py-2.5 text-[14px] font-bold text-st-flag-fg"
          : "m-0 text-[13px] text-ink-muted"
      }
    >
      {line.tone === "warning" ? "Behind: " : null}
      {line.text}
    </p>
  );
}
