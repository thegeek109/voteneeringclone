/** Roles from docs/requirements/situation-room-v1.md, section 2. */
export type Role = "agent" | "coordinator" | "admin" | "super_admin" | "legal" | "executive";

/** A coordinator sees one LGA, or one ward inside it. Scope is enforced on the server. */
export type Scope =
  | { level: "state" }
  | { level: "lga"; lgaCode: string }
  | { level: "ward"; lgaCode: string; wardCode: string };

export interface UserSummary {
  displayName: string;
  role: Role;
  scope: Scope;
}
