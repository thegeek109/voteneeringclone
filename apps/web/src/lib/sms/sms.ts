/**
 * Agent PINs by SMS (eBulkSMS): what the room says about each message and
 * about sending as a whole. The API never returns a PIN or a full phone
 * number with a message; nothing here stores one.
 * No "@/" imports: the Node test runner loads this file directly.
 */

export type SmsStatus = "queued" | "sent" | "delivered" | "failed" | "cancelled";

/** GET /sms/messages[/{id}]: one PIN message. */
export interface SmsMessage {
  id: string;
  agent_id: string;
  agent_name: string | null;
  phone_last4: string | null;
  batch_id: string | null;
  status: SmsStatus;
  reason: string | null;
  provider_status: string | null;
  /** Units charged (a decimal string), once sent. */
  units: string | number | null;
  attempts: number;
  /** Failed for a reason the system never retries (a person may resend). */
  permanent: boolean;
  test_allowlisted: boolean;
  created_at: string;
  sent_at: string | null;
  finished_at: string | null;
  dlr_status: string | null;
  dlr_at: string | null;
  pin_applied: boolean;
  can_resend: boolean;
}

/** GET /sms/status. Balance fields are null except for super admins. */
export interface SmsState {
  provider: string;
  ready: boolean;
  paused: boolean;
  paused_at: string | null;
  paused_reason: string | null;
  paused_message: string | null;
  balance: string | number | null;
  balance_at: string | null;
  balance_error: string | null;
  low_balance: boolean;
  low_balance_below: number | null;
  counts: Record<SmsStatus, number>;
}

export interface SmsLabel {
  label: string;
  tone: "ok" | "warning" | "danger" | "none";
}

/** Every status has a text label; colour only repeats it. "not_sent": the agent may not be texted. */
export function smsStatusLabel(status: SmsStatus | "not_sent"): SmsLabel {
  switch (status) {
    case "queued":
      return { label: "Queued", tone: "none" };
    case "sent":
      return { label: "Sent", tone: "ok" };
    case "delivered":
      return { label: "Delivered", tone: "ok" };
    case "failed":
      return { label: "Failed", tone: "danger" };
    case "cancelled":
      return { label: "Cancelled", tone: "none" };
    case "not_sent":
      return { label: "Not sent", tone: "warning" };
  }
}

/** Still changing: the screen keeps asking. "sent" waits for the delivery report (up to 24 h), so it counts as settled here. */
export function smsSettled(status: SmsStatus): boolean {
  return status !== "queued";
}

/** "1.5" → "1.5 units"; nothing until sent. */
export function unitsText(units: string | number | null): string {
  if (units === null || units === "") return "";
  const n = Number(units);
  if (!Number.isFinite(n)) return "";
  const shown = Number.isInteger(n) ? String(n) : String(Number(n.toFixed(4)));
  return `${shown} ${n === 1 ? "unit" : "units"}`;
}

/** "…0012": the only part of a number the room shows with a message. */
export function phoneTail(last4: string | null): string {
  return last4 ? `…${last4}` : "No number";
}

/** One line per message: what happened, in plain words. */
export function smsDetail(m: Pick<SmsMessage, "status" | "reason" | "units" | "dlr_status" | "permanent">): string {
  const parts: string[] = [];
  if (m.reason) parts.push(m.reason);
  if (m.status === "failed" && m.permanent) parts.push("The system will not send it again; resend after fixing the number.");
  const units = unitsText(m.units);
  if (units) parts.push(units);
  if (m.status === "sent" && !m.dlr_status) parts.push("Waiting for the delivery report.");
  return parts.join(" · ");
}

/** Counts for a batch: "12 sent or delivered, 3 queued, 1 failed". */
export function batchSummary(items: Array<{ status: SmsStatus | "not_sent" }>): string {
  const n = { done: 0, queued: 0, failed: 0, cancelled: 0, not_sent: 0 };
  for (const i of items) {
    if (i.status === "sent" || i.status === "delivered") n.done++;
    else if (i.status === "queued") n.queued++;
    else if (i.status === "failed") n.failed++;
    else if (i.status === "cancelled") n.cancelled++;
    else n.not_sent++;
  }
  const parts = [`${n.done} sent or delivered`];
  if (n.queued) parts.push(`${n.queued} queued`);
  if (n.failed) parts.push(`${n.failed} failed`);
  if (n.cancelled) parts.push(`${n.cancelled} cancelled`);
  if (n.not_sent) parts.push(`${n.not_sent} not sent`);
  return parts.join(", ");
}

/** The super admins' line when sending is paused. */
export function pausedLine(s: Pick<SmsState, "paused" | "paused_reason" | "paused_message">): string | null {
  if (!s.paused) return null;
  const why = s.paused_message ?? "eBulkSMS refused a message.";
  const fix =
    s.paused_reason === "INSUFFICIENT_CREDIT"
      ? "Top up the eBulkSMS account, then resume."
      : "Check the eBulkSMS account and the SMS settings, then resume.";
  return `SMS sending is paused. ${why} ${fix} Messages wait; none is lost.`;
}

/** The balance line for super admins. */
export function balanceLine(s: Pick<SmsState, "balance" | "balance_error" | "low_balance" | "low_balance_below">): string {
  if (s.balance_error) return `Balance not read: ${s.balance_error}`;
  if (s.balance === null) return "Balance not read yet.";
  const n = Number(s.balance);
  const shown = Number.isFinite(n) ? n.toLocaleString("en-NG", { maximumFractionDigits: 2 }) : String(s.balance);
  const low = s.low_balance ? ` Low: below ${s.low_balance_below?.toLocaleString("en-NG")} units.` : "";
  return `${shown} units left.${low}`;
}
