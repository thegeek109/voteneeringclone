/**
 * An agent's arrival on the Agents screen: "Arrived 07:42" or "Not arrived",
 * then the status taps ("Accreditation started 07:55", "Voting started
 * 08:10"). Nothing before check-in opens (the server sends no arrival then).
 */

import type { Arrival } from "../api/types.ts";

const clock = new Intl.DateTimeFormat("en-GB", { timeZone: "Africa/Lagos", hour: "2-digit", minute: "2-digit", hour12: false });

function at(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : clock.format(d);
}

export function arrivalLines(arrival: Arrival | null | undefined): { text: string; arrived: boolean }[] {
  if (!arrival) return [];
  if (!arrival.arrived_at) return [{ text: "Not arrived", arrived: false }];
  const lines = [{ text: `Arrived ${at(arrival.arrived_at)}`, arrived: true }];
  if (arrival.accreditation_started_at) lines.push({ text: `Accreditation started ${at(arrival.accreditation_started_at)}`, arrived: true });
  if (arrival.voting_started_at) lines.push({ text: `Voting started ${at(arrival.voting_started_at)}`, arrived: true });
  return lines;
}
