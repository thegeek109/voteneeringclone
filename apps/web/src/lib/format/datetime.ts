import { EM_DASH } from "./number.ts";

const dateTimeFormatter = new Intl.DateTimeFormat("en-NG", {
  timeZone: "Africa/Lagos",
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
  timeZoneName: "short",
});

/** Formats an ISO-8601 timestamp as a date and time in Africa/Lagos. */
export function formatDateTimeLagos(
  iso: string | null | undefined,
): string {
  if (!iso) return EM_DASH;

  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? EM_DASH : dateTimeFormatter.format(date);
}

export function formatAge(iso: string, nowMs: number): string {
  const timestamp = Date.parse(iso);
  if (!Number.isFinite(timestamp) || !Number.isFinite(nowMs)) return EM_DASH;

  const seconds = Math.max(0, Math.round((nowMs - timestamp) / 1000));
  if (seconds < 60) return "just now";

  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;

  const hours = Math.round(minutes / 60);
  return hours < 48
    ? `${hours} h ago`
    : `${Math.round(hours / 24)} d ago`;
}
