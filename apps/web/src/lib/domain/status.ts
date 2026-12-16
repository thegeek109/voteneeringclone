/**
 * Statuses from docs/requirements/situation-room-v1.md, section 6.
 * Every figure is agent-reported, never "official". Every status has a text label.
 */

/** Server-side status of one polling-unit result. */
export const RESULT_STATUSES = [
  "not_reported",
  "awaiting_check",
  "flagged",
  "checked",
  "rejected",
] as const;

export type ResultStatus = (typeof RESULT_STATUSES)[number];

/** Status on the agent's phone, before the server has the result. */
export const PHONE_STATUSES = [
  "draft",
  "saved_on_phone",
  "sending",
  "received",
] as const;

export type PhoneStatus = (typeof PHONE_STATUSES)[number];

export interface StatusMeta {
  key: ResultStatus;
  /** Label on detail screens. */
  label: string;
  /** Label on dashboards and tables ("Checked" shows as "Confirmed"). */
  dashboardLabel: string;
  description: string;
  /** Tailwind classes; colours come from the tokens in globals.css. */
  badgeClassName: string;
  /** True when the result's figures count in dashboard totals. */
  countsInTotals: boolean;
}

export const STATUS_META: Record<ResultStatus, StatusMeta> = {
  not_reported: {
    key: "not_reported",
    label: "Not reported",
    dashboardLabel: "Not reported",
    description: "No result has been submitted for this polling unit yet.",
    badgeClassName: "bg-st-none-bg text-st-none-fg",
    countsInTotals: false,
  },
  awaiting_check: {
    key: "awaiting_check",
    label: "Awaiting check",
    dashboardLabel: "Awaiting check",
    description:
      "The agent submitted the result and all checks passed. No reviewer has looked at it yet.",
    badgeClassName: "bg-st-wait-bg text-st-wait-fg",
    countsInTotals: true,
  },
  flagged: {
    key: "flagged",
    label: "Flagged",
    dashboardLabel: "Flagged",
    description:
      "A check failed, or the figures need a person to look at them. The figures are unchanged.",
    badgeClassName: "bg-st-flag-bg text-st-flag-fg",
    countsInTotals: true,
  },
  checked: {
    key: "checked",
    label: "Checked",
    dashboardLabel: "Confirmed",
    description:
      "A coordinator or admin compared the figures with the photo of the result sheet.",
    badgeClassName: "bg-st-ok-bg text-st-ok-fg",
    countsInTotals: true,
  },
  rejected: {
    key: "rejected",
    label: "Rejected",
    dashboardLabel: "Rejected",
    description:
      "Set aside with a recorded reason. Kept for the record and left out of all totals.",
    badgeClassName: "bg-st-none-bg text-st-none-fg",
    countsInTotals: false,
  },
};

export const PHONE_STATUS_LABEL: Record<PhoneStatus, string> = {
  draft: "Draft",
  saved_on_phone: "Saved on phone",
  sending: "Sending",
  received: "Received",
};

const API_STATUS: Record<string, ResultStatus> = Object.fromEntries(
  RESULT_STATUSES.map((status) => [status, status]),
);

export function parseResultStatus(raw: string): ResultStatus | null {
  return API_STATUS[raw] ?? null;
}

export function statusLabel(
  status: ResultStatus,
  surface: "dashboard" | "detail" = "detail",
): string {
  const meta = STATUS_META[status];
  return surface === "dashboard" ? meta.dashboardLabel : meta.label;
}

export function countsInTotals(status: ResultStatus): boolean {
  return STATUS_META[status].countsInTotals;
}
