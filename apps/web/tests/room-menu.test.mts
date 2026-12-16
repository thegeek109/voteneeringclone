import assert from "node:assert/strict";
import test from "node:test";

import { badgeText, currentItem, menuFor } from "../src/lib/room/menu.ts";

const names = (role: Parameters<typeof menuFor>[0]) => menuFor(role).map((g) => g.name);
const labels = (role: Parameters<typeof menuFor>[0]) => menuFor(role).flatMap((g) => g.items.map((i) => i.label));

test("admins see Monitor, Field, Records and Admin", () => {
  assert.deepEqual(names("admin"), ["Monitor", "Field", "Records", "Admin"]);
  assert.deepEqual(names("super_admin"), ["Monitor", "Field", "Records", "Admin"]);
});

test("Admin holds Setup, Elections and Staff", () => {
  for (const role of ["admin", "super_admin"] as const) {
    const admin = menuFor(role).find((g) => g.name === "Admin");
    assert.deepEqual(admin?.items.map((i) => [i.label, i.href]), [
      ["Setup", "/room/setup?tab=pus"],
      ["Elections", "/room/elections"],
      ["Staff", "/room/staff"],
    ]);
  }
  assert.ok(!labels("legal").includes("Staff"));
});

test("coordinators see no Admin group", () => {
  assert.deepEqual(names("coordinator"), ["Monitor", "Field", "Records"]);
  assert.ok(!labels("coordinator").includes("Setup"));
  assert.ok(!labels("coordinator").includes("Staff"));
});

test("the legal team sees only the legal desk, incidents, the INEC comparison and evidence", () => {
  assert.deepEqual(labels("legal"), ["Legal desk", "Incidents", "INEC comparison", "Evidence"]);
  for (const hidden of ["Overview", "Results", "Review queue", "Agents", "Setup"]) assert.ok(!labels("legal").includes(hidden));
});

test("demo screens only in demo builds", () => {
  assert.ok(!labels("admin").includes("More screens (demo)"));
  assert.ok(menuFor("admin", { demo: true }).some((g) => g.name === "Demo"));
});

test("the current item follows the page, and Setup's tab", () => {
  const admin = menuFor("admin");
  assert.equal(currentItem(admin, "/room/inec/pu", "code=31-12-02-006"), "inec");
  assert.equal(currentItem(admin, "/room/inec-comparison/ward/31-12-02"), "inec");
  assert.equal(menuFor("admin").flatMap((g) => g.items).find((i) => i.id === "inec")?.href, "/room/inec-comparison");
  assert.equal(currentItem(admin, "/room/flags"), "review");
  // Agents is its own screen (the drill-down); Setup's agent lists tab is Admin > Setup.
  assert.equal(currentItem(admin, "/room/agents"), "agents");
  assert.equal(currentItem(admin, "/room/setup", "tab=agents"), "setup");
  assert.equal(currentItem(admin, "/room/setup", "tab=pus"), "setup");
  assert.equal(currentItem(admin, "/room/setup"), "setup");
  assert.equal(currentItem(menuFor("coordinator"), "/room/agents"), "agents");
  assert.equal(currentItem(admin, "/room"), null);
  assert.equal(currentItem(admin, "/room/staff"), "staff");

});

test("badge text", () => {
  assert.equal(badgeText(0), null);
  assert.equal(badgeText(undefined), null);
  assert.equal(badgeText(3), "3");
  assert.equal(badgeText(250), "99+");
});

test("Elections is for admins only", () => {
  assert.equal(currentItem(menuFor("admin"), "/room/elections"), "elections");
  assert.equal(menuFor("coordinator").some((g) => g.items.some((i) => i.id === "elections")), false);
  assert.equal(menuFor("legal").some((g) => g.items.some((i) => i.id === "elections")), false);
});

test("Incidents sits under Field for staff, with the open danger alert count", () => {
  for (const role of ["coordinator", "admin", "super_admin"] as const) {
    const field = menuFor(role).find((g) => g.name === "Field");
    assert.deepEqual(field?.items.map((i) => [i.label, i.href, i.badge ?? null]), [
      ["Agents", "/room/agents", null],
      ["Incidents", "/room/incidents", "danger"],
    ]);
  }
  assert.equal(currentItem(menuFor("admin"), "/room/incidents"), "incidents");
});
