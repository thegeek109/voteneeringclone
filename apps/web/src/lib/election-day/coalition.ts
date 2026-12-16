/**
 * The coalition agent's phone: GET /me/coalition and the words around it.
 * Ward coalition agents send the ward collation sheet (EC8B), local
 * government coalition agents the LGA collation sheet (EC8C): totals only,
 * one sheet per election of the day with their level.
 *
 * Relative .ts imports: this module also runs under Node's test runner.
 */
import { areaName } from "../format/area.ts";
import type { CollationLevel } from "../outbox/types.ts";

export interface CoalitionArea {
  level: CollationLevel;
  form: string;
  form_title: string;
  /** "31-12-02" (ward) or "31-12" (LGA): text, leading zeros kept. */
  code: string;
  name: string;
  lga_name: string;
  state_name: string;
}

export interface CoalitionSheet {
  id: string;
  type: string;
  label: string;
  short_label: string;
  status: string;
  result_id: string | null;
  version_number: number | null;
}

/** GET /api/v1/me/coalition */
export interface CoalitionHome {
  agent_type: CollationLevel;
  type_label: string;
  area: CoalitionArea | null;
  election_day_id: string | null;
  election_day_label: string | null;
  in_progress: boolean;
  message: string | null;
  sheets: CoalitionSheet[];
}

export const COALITION_PATH = "/me/coalition";

/** Does /auth/me describe a coalition agent? */
export function isCoalitionAgent(me: { role: string; agent_type?: string | null }): boolean {
  return me.role === "agent" && (me.agent_type === "ward" || me.agent_type === "lga");
}

/** The home's heading: "Chedi ward", "Kano Municipal LGA", or what is missing. */
export function coalitionHeading(home: Pick<CoalitionHome, "area" | "agent_type">): string {
  if (!home.area) return home.agent_type === "lga" ? "No local government yet" : "No ward yet";
  return `${areaName(home.area.name)} ${home.area.level === "lga" ? "LGA" : "ward"}`;
}

/**
 * "You send the ward collation sheet (EC8B) for Governorship and State House
 * of Assembly." The elections in the day's order, joined in words.
 */
export function coalitionSheetsLine(area: Pick<CoalitionArea, "form" | "form_title">, titles: string[]): string {
  const what = `the ${area.form_title.toLowerCase()} (${area.form})`;
  if (titles.length === 0) return `You have no ${area.form} to send today.`;
  const list = titles.length === 1 ? titles[0] : `${titles.slice(0, -1).join(", ")} and ${titles.at(-1)}`;
  return `You send ${what} for ${list}.`;
}
