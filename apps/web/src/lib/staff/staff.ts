/**
 * The Staff screen (Admin > Staff): accounts that sign in with email,
 * password and an authenticator app. Who may add or change what follows the
 * API (app/services/users.py): super admins manage every role, admins manage
 * coordinators. The API enforces it on every request; this only decides what
 * the screen offers.
 *
 * No "@/" imports: the Node test runner loads this file directly.
 */

export type StaffRole = "coordinator" | "admin" | "super_admin" | "legal" | "executive";

export interface StaffAccount {
  id: string;
  role: StaffRole;
  full_name: string;
  email: string | null;
  phone: string | null;
  is_active: boolean;
  mfa_enabled: boolean;
  password_must_change: boolean;
  locked: boolean;
  scope_lga_id: string | null;
  scope_ward_id: string | null;
  area: string | null;
  exec_election_id?: string | null;
  exec_area_level?: ExecAreaLevel | null;
  exec_area_id?: string | null;
  last_login_at: string | null;
  can_manage: boolean;
  is_self: boolean;
}

export interface CreatedStaff extends StaffAccount {
  temporary_password: string;
}

export const STAFF_ROLE_LABEL: Record<StaffRole, string> = {
  coordinator: "Coordinator",
  admin: "Admin",
  super_admin: "Super admin",
  legal: "Legal",
  executive: "Executive",
};

/** What each role is for, under the role choice on the add form. */
export const STAFF_ROLE_HINT: Record<StaffRole, string> = {
  coordinator: "Monitors one LGA or one ward.",
  admin: "Whole country. Manages setup, agents and coordinators.",
  super_admin: "Whole country. Everything an admin does, plus admins and legal accounts.",
  legal: "Whole country. Legal desk, INEC comparison and evidence only.",
  executive: "Party leaders. Read-only dashboard: approved figures, arrivals, INEC and incidents. No agent names or phones.",
};

const ORDER: StaffRole[] = ["super_admin", "admin", "coordinator", "legal", "executive"];

/** The roles this viewer may add. */
export function addableRoles(viewer: string): StaffRole[] {
  if (viewer === "super_admin") return ORDER;
  if (viewer === "admin") return ["coordinator"];
  return [];
}

export type RoleFilter = StaffRole | "all";

export const ROLE_FILTERS: Array<{ id: RoleFilter; label: string }> = [
  { id: "all", label: "All roles" },
  ...ORDER.map((r) => ({ id: r, label: STAFF_ROLE_LABEL[r] })),
];

/** Search by name, email, phone or area; filter by role. Sorted by role, then name. */
export function filterStaff(list: StaffAccount[], query: string, role: RoleFilter): StaffAccount[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const digits = query.replace(/\D/g, "");
  return list
    .filter((u) => role === "all" || u.role === role)
    .filter((u) => {
      if (!words.length) return true;
      const text = [u.full_name, u.email, u.area, STAFF_ROLE_LABEL[u.role]].join(" ").toLowerCase();
      if (words.every((w) => text.includes(w))) return true;
      // Phone: "0803 111 2222" finds +2348031112222.
      const phone = (u.phone ?? "").replace(/\D/g, "");
      const national = digits.replace(/^0/, "");
      return national.length >= 4 && phone.includes(national);
    })
    .sort((a, b) => ORDER.indexOf(a.role) - ORDER.indexOf(b.role) || a.full_name.localeCompare(b.full_name));
}

export function roleCounts(list: StaffAccount[]): Record<RoleFilter, number> {
  const out = { all: list.length, coordinator: 0, admin: 0, super_admin: 0, legal: 0, executive: 0 } as Record<RoleFilter, number>;
  for (const u of list) out[u.role] += 1;
  return out;
}

export type StaffAction = "reset_password" | "reset_mfa" | "unlock" | "deactivate" | "reactivate";

/**
 * The actions a row offers. Nothing on your own account (ask another super
 * admin), nothing on a role you may not manage. The API also refuses to
 * deactivate the last active super admin.
 */
export function actionsFor(u: StaffAccount): StaffAction[] {
  if (!u.can_manage || u.is_self) return [];
  if (!u.is_active) return ["reactivate"];
  const out: StaffAction[] = ["reset_password"];
  if (u.mfa_enabled) out.push("reset_mfa");
  if (u.locked) out.push("unlock");
  out.push("deactivate");
  return out;
}

export const ACTION_COPY: Record<
  StaffAction,
  { label: string; title: string; what: string; confirm: string; danger?: boolean }
> = {
  reset_password: {
    label: "Reset password",
    title: "Reset password",
    what:
      "Their current password stops working at once and they are signed out everywhere. You get a new " +
      "temporary password to give them; they set their own at the next sign-in.",
    confirm: "Reset password",
  },
  reset_mfa: {
    label: "Reset authenticator",
    title: "Reset authenticator",
    what:
      "Their authenticator app stops working for this account and they are signed out. At the next sign-in " +
      "they scan a new code. Use this when they lose or change their phone.",
    confirm: "Reset authenticator",
  },
  unlock: {
    label: "Unlock",
    title: "Unlock sign-in",
    what: "Lifts the lock from wrong attempts now. Their password and authenticator stay the same.",
    confirm: "Unlock",
  },
  deactivate: {
    label: "Deactivate",
    title: "Deactivate account",
    what:
      "They are signed out everywhere and cannot sign in. Nothing they did is deleted. You can reactivate " +
      "the account later.",
    confirm: "Deactivate",
    danger: true,
  },
  reactivate: {
    label: "Reactivate",
    title: "Reactivate account",
    what:
      "They can sign in again with their existing password and authenticator. If they have forgotten the " +
      "password, reset it after reactivating.",
    confirm: "Reactivate",
  },
};

export type ExecAreaLevel =
  | "state"
  | "senatorial_district"
  | "federal_constituency"
  | "state_constituency"
  | "lga"
  | "ward";

/** A race's own area (picked after its state): Senate district, federal or state constituency. */
export const RACE_AREA_LEVELS: ReadonlyArray<ExecAreaLevel> = [
  "senatorial_district",
  "federal_constituency",
  "state_constituency",
];

/** What each race-area level is called, and where its list comes from. */
export const RACE_AREA: Record<string, { noun: string; path: string }> = {
  senatorial_district: { noun: "Senate district", path: "/senatorial-districts" },
  federal_constituency: { noun: "federal constituency", path: "/federal-constituencies" },
  state_constituency: { noun: "state constituency", path: "/state-constituencies" },
};

export interface NewStaff {
  role: StaffRole | "";
  full_name: string;
  email: string;
  phone: string;
  areaLevel: "lga" | "ward";
  lgaId: string;
  wardId: string;
  /** Executives: everything, or one election plus one area. */
  execScope: "all" | "one";
  execElectionId: string;
  execLevel: ExecAreaLevel;
  stateId: string;
  /** A Senate district or constituency (race levels). */
  raceAreaId: string;
}

export const EMPTY_NEW_STAFF: NewStaff = {
  role: "",
  full_name: "",
  email: "",
  phone: "",
  areaLevel: "lga",
  lgaId: "",
  wardId: "",
  execScope: "all",
  execElectionId: "",
  execLevel: "state",
  stateId: "",
  raceAreaId: "",
};

/** The first thing wrong with the add form, or null. The API checks again. */
export function newStaffProblem(f: NewStaff): string | null {
  if (!f.full_name.trim()) return "Enter their name.";
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(f.email.trim())) return "Enter a valid email address.";
  if (!f.role) return "Choose a role.";
  if (f.role === "coordinator") {
    if (!f.lgaId) return "Choose the coordinator's LGA.";
    if (f.areaLevel === "ward" && !f.wardId) return "Choose the coordinator's ward.";
  }
  if (f.role === "executive" && f.execScope === "one") {
    if (!f.execElectionId) return "Choose the election they see.";
    if (f.execLevel === "state" && !f.stateId) return "Choose the state they see.";
    if (RACE_AREA_LEVELS.includes(f.execLevel)) {
      if (!f.stateId) return "Choose the state first.";
      if (!f.raceAreaId) return `Choose the ${RACE_AREA[f.execLevel].noun} they see.`;
      return null;
    }
    if (f.execLevel !== "state" && !f.lgaId) return "Choose the LGA they see.";
    if (f.execLevel === "ward" && !f.wardId) return "Choose the ward they see.";
  }
  return null;
}

/** The request body for POST /users. */
export function newStaffBody(f: NewStaff): Record<string, string> {
  const body: Record<string, string> = {
    role: f.role,
    full_name: f.full_name.trim(),
    email: f.email.trim(),
  };
  if (f.phone.trim()) body.phone = f.phone.trim();
  if (f.role === "coordinator") {
    if (f.areaLevel === "ward") body.scope_ward_id = f.wardId;
    else body.scope_lga_id = f.lgaId;
  }
  if (f.role === "executive" && f.execScope === "one") {
    body.exec_election_id = f.execElectionId;
    body.exec_area_level = f.execLevel;
    body.exec_area_id = RACE_AREA_LEVELS.includes(f.execLevel)
      ? f.raceAreaId
      : f.execLevel === "state"
        ? f.stateId
        : f.execLevel === "lga"
          ? f.lgaId
          : f.wardId;
  }
  return body;
}

/** "K7QM-2WXR-H9TD-PB4N" -> "••••-••••-••••-••••": the groups stay, no character shows. */
export function maskTemporaryPassword(password: string): string {
  return password.replace(/[^-\s]/g, "•");
}
