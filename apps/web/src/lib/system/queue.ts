/**
 * The background job queue line in the room (admins and super admins):
 * GET /system/queue. The server writes the warning in plain words; this
 * only decides the tone and a short line when all is well.
 */

export type QueueStatus = {
  waiting: number;
  running: number;
  oldest_wait_seconds: number | null;
  ocr_waiting: number;
  ocr_oldest_wait_seconds: number | null;
  last_finished_at: string | null;
  behind: boolean;
  message: string;
};

export const QUEUE_PATH = "/system/queue";
export const QUEUE_POLL_MS = 30_000;

/** Who sees the line. */
export function seesQueue(role: string): boolean {
  return role === "admin" || role === "super_admin";
}

/** "0:45", "12 min", "2 h 5 min": how long the oldest job has waited. */
export function waitText(seconds: number | null): string {
  if (seconds === null) return "";
  if (seconds < 60) return `${seconds} s`;
  const m = Math.floor(seconds / 60);
  if (m < 60) return `${m} min`;
  return `${Math.floor(m / 60)} h ${m % 60} min`;
}

/** The line: the server's warning when behind, else a short summary. */
export function queueLine(q: QueueStatus): { tone: "warning" | "neutral"; text: string } {
  if (q.behind) return { tone: "warning", text: q.message };
  if (q.waiting === 0 && q.running === 0) return { tone: "neutral", text: "Background jobs: none waiting." };
  const oldest = q.oldest_wait_seconds !== null && q.waiting > 0 ? `, oldest waiting ${waitText(q.oldest_wait_seconds)}` : "";
  return {
    tone: "neutral",
    text: `Background jobs: ${q.waiting} waiting${oldest}; ${q.running} running.`,
  };
}
