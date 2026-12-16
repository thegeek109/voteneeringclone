import assert from "node:assert/strict";
import test from "node:test";

import {
  actionsFor,
  addableRoles,
  EMPTY_NEW_STAFF,
  filterStaff,
  maskTemporaryPassword,
  newStaffBody,
  newStaffProblem,
  roleCounts,
  type StaffAccount,
} from "../src/lib/staff/staff.ts";

function account(over: Partial<StaffAccount>): StaffAccount {
  return {
    id: over.email ?? "x",
    role: "admin",
    full_name: "Test Person",
    email: "test@example.org",
    phone: null,
    is_active: true,
    mfa_enabled: true,
    password_must_change: false,
    locked: false,
    scope_lga_id: null,
    scope_ward_id: null,
    area: null,
    last_login_at: null,
    can_manage: true,
    is_self: false,
    ...over,
  };
}

test("only super admins add admins, super admins and legal accounts", () => {
  assert.deepEqual(addableRoles("super_admin"), ["super_admin", "admin", "coordinator", "legal", "executive"]);
  assert.deepEqual(addableRoles("admin"), ["coordinator"]);
  assert.deepEqual(addableRoles("coordinator"), []);
  assert.deepEqual(addableRoles("legal"), []);
});

test("nothing is offered on your own account or on a role you cannot manage", () => {
  assert.deepEqual(actionsFor(account({ is_self: true })), []);
  assert.deepEqual(actionsFor(account({ can_manage: false })), []);
});

test("actions follow the account's state", () => {
  assert.deepEqual(actionsFor(account({})), ["reset_password", "reset_mfa", "deactivate"]);
  assert.deepEqual(actionsFor(account({ mfa_enabled: false })), ["reset_password", "deactivate"]);
  assert.deepEqual(actionsFor(account({ locked: true })), ["reset_password", "reset_mfa", "unlock", "deactivate"]);
  assert.deepEqual(actionsFor(account({ is_active: false })), ["reactivate"]);
});

test("search by name, email, area or phone; filter by role", () => {
  const list = [
    account({ email: "ada@example.org", full_name: "Ada Obi", role: "legal" }),
    account({ email: "bayo@example.org", full_name: "Bayo Musa", role: "coordinator", area: "Jos North LGA", phone: "+2348031112222" }),
    account({ email: "chi@example.org", full_name: "Chi Eze", role: "super_admin" }),
  ];
  assert.deepEqual(filterStaff(list, "", "all").map((u) => u.full_name), ["Chi Eze", "Bayo Musa", "Ada Obi"]);
  assert.deepEqual(filterStaff(list, "jos north", "all").map((u) => u.full_name), ["Bayo Musa"]);
  assert.deepEqual(filterStaff(list, "ADA@", "all").map((u) => u.full_name), ["Ada Obi"]);
  assert.deepEqual(filterStaff(list, "0803 111", "all").map((u) => u.full_name), ["Bayo Musa"]);
  assert.deepEqual(filterStaff(list, "", "legal").map((u) => u.full_name), ["Ada Obi"]);
  assert.deepEqual(filterStaff(list, "bayo", "legal"), []);
  assert.deepEqual(roleCounts(list), { all: 3, coordinator: 1, admin: 0, super_admin: 1, legal: 1, executive: 0 });
});

test("the add form: a coordinator needs an LGA or a ward, nobody else has one", () => {
  const base = { ...EMPTY_NEW_STAFF, full_name: " Ada Obi ", email: "ada@example.org " };
  assert.equal(newStaffProblem({ ...base, full_name: "" }), "Enter their name.");
  assert.equal(newStaffProblem({ ...base, email: "ada" }), "Enter a valid email address.");
  assert.equal(newStaffProblem(base), "Choose a role.");
  assert.equal(newStaffProblem({ ...base, role: "coordinator" }), "Choose the coordinator's LGA.");
  assert.equal(newStaffProblem({ ...base, role: "coordinator", lgaId: "L", areaLevel: "ward" }), "Choose the coordinator's ward.");
  assert.equal(newStaffProblem({ ...base, role: "legal" }), null);

  assert.deepEqual(newStaffBody({ ...base, role: "legal", lgaId: "L" }), {
    role: "legal", full_name: "Ada Obi", email: "ada@example.org",
  });
  assert.deepEqual(newStaffBody({ ...base, role: "coordinator", lgaId: "L", phone: "0803 111 2222" }), {
    role: "coordinator", full_name: "Ada Obi", email: "ada@example.org", phone: "0803 111 2222", scope_lga_id: "L",
  });
  assert.deepEqual(newStaffBody({ ...base, role: "coordinator", lgaId: "L", areaLevel: "ward", wardId: "W" }), {
    role: "coordinator", full_name: "Ada Obi", email: "ada@example.org", scope_ward_id: "W",
  });
  // Never a password: the system makes it.
  assert.ok(!("password" in newStaffBody({ ...base, role: "legal" })));
});

test("a temporary password is hidden as dots in the same groups", () => {
  const masked = maskTemporaryPassword("K7QM-2WXR-H9TD-PB4N");
  assert.equal(masked, "••••-••••-••••-••••");
  assert.doesNotMatch(masked, /[A-Z0-9]/);
});
