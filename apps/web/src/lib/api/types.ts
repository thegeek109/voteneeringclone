/** Shapes returned by the FastAPI app (apps/api/app/api/v1). */
import type { SmsMessage } from "@/lib/sms/sms";
import type { Role } from "@/lib/auth/types";
import type { CallRecord } from "@/lib/calls/calls";

export interface Me {
  id: string;
  role: Role;
  full_name: string;
  phone: string | null;
  email: string | null;
  pin_set: boolean;
  scope: { level: "lga" | "ward"; id: string; name: string; lga_name: string } | null;
  /** The client this deployment serves (CLIENT_NAME); signed-in users only. */
  client_name: string | null;
  /** CLIENT_PARTY: the client's party code, or null (no lead line, no highlight). */
  client_party: string | null;
  /** Agents: polling_unit (EC8A), ward (EC8B) or lga (EC8C). Missing from older servers: polling_unit. */
  agent_type?: "polling_unit" | "ward" | "lga";
  /** Executives: what they see ("All elections and areas" or "<election> · <area>"). */
  exec_scope?: string | null;
}

export interface PollingUnitRef {
  id: string;
  /** Full INEC code as text, e.g. "31-12-02-006" (the canonical form). */
  code: string;
  name: string;
  registered_voters: number | null;
  ward_id: string;
  ward_code: string;
  ward_name: string;
  lga_id: string;
  lga_code: string;
  lga_name: string;
}

export interface Assignment {
  id: string;
  assigned_at: string;
  polling_unit: PollingUnitRef;
  /** The election it is for (null: an older, day-less row). */
  election_id?: string | null;
}

/** One election an agent covers at their polling unit that day. */
export interface ElectionChip {
  id: string;
  type: string;
  /** "Senate", "House of Reps". */
  short_label: string;
}

/** One of the signed-in agent's own elections (GET /me/assignment). */
export interface MyElection extends ElectionChip {
  label: string;
  /** The election's area holding their polling unit ("Plateau North"). */
  area_name: string | null;
}

/** GET /me/assignment: the agent's polling unit for the election day in
 * progress, else for the next day they are listed for. */
export interface MyAssignment extends Assignment {
  election_day_id: string | null;
  election_day_label: string | null;
  in_progress: boolean;
  /** The elections they cover there that day, in the day's order (only theirs). */
  elections: MyElection[];
}

export interface Agent {
  id: string;
  full_name: string;
  phone: string | null;
  is_active: boolean;
  /** The PIN itself is never sent again after it is issued. */
  has_pin: boolean;
  pin_set_at: string | null;
  locked: boolean;
  locked_until: string | null;
  last_login_at: string | null;
  assignment: Assignment | null;
  /** Every election they cover at that polling unit that day ("Senate"), in the day's order. */
  elections?: ElectionChip[];
  /** A caller recorded "Wrong number"; cleared by a new number or a Reached call. */
  phone_may_be_wrong: boolean;
  last_call: CallRecord | null;
  /** On the election's list once check-in has opened: arrived or not, and the taps. */
  arrival?: Arrival | null;
  /** Other names they go by (Agents list only), for voice and typed calling. */
  aliases?: AgentAlias[];
}

/** Another name an agent goes by ("Mama Ngozi"). Staff only; never on the live site. */
export interface AgentAlias {
  id: string;
  alias: string;
  created_at: string;
}

/** The agent's day (Agents screen), at the times the phone recorded. */
export interface Arrival {
  arrived_at: string | null;
  accreditation_started_at: string | null;
  voting_started_at: string | null;
}

/** GET /agents/find: one quick-find hit and why it matched. */
export interface FoundAgent {
  agent: Agent;
  matched: "name" | "pu_name" | "pu_code" | "phone";
}

/** POST /agents/{id}/pin: the new PIN, shown once ("show" only). */
export interface IssuedPin {
  agent_id: string;
  full_name: string;
  phone: string | null;
  deliver: "show" | "sms";
  pin: string | null;
  /** "sms": the queued message (GET /sms/messages/{id} follows it). */
  sms?: SmsMessage | null;
}

/** One slip (or, with "sms", one queued message) from POST /agents/pins. */
export interface PinSlip {
  agent_id: string;
  full_name: string;
  phone: string | null;
  pu_code: string | null;
  pu_name: string | null;
  ward_name: string | null;
  lga_name: string | null;
  /** "pu" (polling-unit agent), "ward" or "lga" (coalition agent). */
  level?: "pu" | "ward" | "lga";
  /** "show" only; never with "sms". */
  pin: string | null;
  sms_message_id?: string | null;
  /** "sms": queued, or not_sent (sms_reason says why). */
  sms_status?: "queued" | "not_sent" | null;
  sms_reason?: string | null;
}

export interface PinSlips {
  count: number;
  items: PinSlip[];
  batch_id?: string | null;
}

export interface AgentRef {
  id: string;
  full_name: string;
  phone: string | null;
}

export interface PollingUnitRow {
  polling_unit: PollingUnitRef;
  agent: AgentRef | null;
  assignment_id: string | null;
}

export interface Page<T> {
  total: number;
  items: T[];
}

export interface Area {
  id: string;
  code: string;
  name: string;
  polling_units: number;
  assigned: number;
  /** GET /lgas: the LGA's state (LGA names repeat across states). */
  state_name?: string | null;
}

export interface RowError {
  line: number;
  pu_code: string;
  message: string;
}

interface ImportBase {
  ok: boolean;
  dry_run: boolean;
  rows: number;
  rows_with_errors: number;
  error_count: number;
  errors: RowError[];
}

export interface PollingUnitImport extends ImportBase {
  created: number;
  updated: number;
  unchanged: number;
  lgas_created: number;
  wards_created: number;
  not_in_file: number;
}

export interface AgentImport extends ImportBase {
  created: number;
  updated: number;
  assigned: number;
}
