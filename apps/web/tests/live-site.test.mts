import assert from "node:assert/strict";
import test from "node:test";

import {
  countsAddUp,
  dayDate,
  differsSentence,
  filterUnits,
  livePageApi,
  livePageHref,
  otherDayLabel,
  parseLivePath,
  percent,
  routeLiveHost,
  liveHosts,
  hostName,
  share,
  signed,
  sortChildren,
  unitCardFigures,
  watClock,
  type AreaChild,
  type WardUnit,
} from "../src/lib/live/site.ts";

test("parses the site's addresses on both hosts", () => {
  assert.deepEqual(parseLivePath("/"), { base: "", link: null, rest: "nigeria" });
  assert.deepEqual(parseLivePath("/live"), { base: "/live", link: null, rest: "nigeria" });
  assert.deepEqual(parseLivePath("/live/"), { base: "/live", link: null, rest: "nigeria" });
  assert.deepEqual(parseLivePath("/2027-01-16/presidential"), {
    base: "",
    link: "2027-01-16/presidential",
    rest: "nigeria",
  });
  assert.deepEqual(parseLivePath("/live/2027-02-06/governorship/ward/31-12-02"), {
    base: "/live",
    link: "2027-02-06/governorship",
    rest: "ward/31-12-02",
  });
  assert.deepEqual(parseLivePath("/2027-01-16/house-of-reps/federal-constituency/31-jos/lga/31-12"), {
    base: "",
    link: "2027-01-16/house-of-reps",
    rest: "federal-constituency/31-jos/lga/31-12",
  });
  for (const bad of ["/room", "/agent/login", "/2027-01-16", "/2027-01-16/presidential/state", "/x/y", "/live/room"]) {
    assert.equal(parseLivePath(bad), null, bad);
  }
});

test("links and API addresses", () => {
  assert.equal(livePageHref("", "2027-01-16/presidential"), "/2027-01-16/presidential");
  assert.equal(livePageHref("/live", "2027-01-16/presidential", "pu/31-12-02-006"), "/live/2027-01-16/presidential/pu/31-12-02-006");
  assert.equal(livePageApi("2027-01-16/presidential"), "/api/v1/live/pages/2027-01-16/presidential");
  assert.equal(livePageApi("2027-01-16/presidential", "state/31"), "/api/v1/live/pages/2027-01-16/presidential/state/31");
});

test("the live host serves only the live site", () => {
  assert.deepEqual(routeLiveHost("/"), { action: "rewrite", to: "/live" });
  assert.deepEqual(routeLiveHost("/2027-01-16/presidential/state/31"), {
    action: "rewrite",
    to: "/live/2027-01-16/presidential/state/31",
  });
  assert.deepEqual(routeLiveHost("/api/v1/live/index"), { action: "next" });
  assert.deepEqual(routeLiveHost("/_next/static/chunks/a.js"), { action: "next" });
  assert.deepEqual(routeLiveHost("/favicon.ico"), { action: "next" });
  for (const blocked of ["/room", "/room/login", "/agent", "/agent/login", "/wall", "/api/v1/auth/me", "/api/v1/live-x", "/live", "/live/2027-01-16/presidential"]) {
    assert.deepEqual(routeLiveHost(blocked), { action: "not_found" }, blocked);
  }
  assert.deepEqual([...liveHosts(" Live.Voteneering.ng, other.example ,")], ["live.voteneering.ng", "other.example"]);
  assert.equal(liveHosts(undefined).size, 0);
  assert.equal(hostName("live.voteneering.ng:443"), "live.voteneering.ng");
});

test("figures read the way the design writes them", () => {
  assert.equal(signed(722), "+722");
  assert.equal(signed(-475), "−475");
  assert.equal(signed(1234), "+1,234");
  assert.equal(signed(0), "0");
  assert.equal(percent(3412, 4105), "83%");
  assert.equal(percent(4104, 4105), "99%");
  assert.equal(percent(0, 0), "0%");
  assert.equal(share(5, 0), "0%");
  assert.equal(share(150, 100), "100.0%");
  assert.equal(watClock("2027-01-16T20:42:00Z"), "21:42");
  assert.equal(watClock(null), null);
  assert.equal(dayDate("2027-01-16"), "Saturday 16 January 2027");
  assert.equal(
    differsSentence(["Accredited voters", "PDP", "Total valid votes"]),
    "Accredited voters, PDP and total valid votes are not the same on the two sheets.",
  );
  assert.equal(differsSentence(["PDP"]), "PDP is not the same on the two sheets.");
});

const child = (name: string, differs: number): AreaChild => ({
  name,
  rest: `lga/${name}`,
  units: 10,
  counts: { match: 10 - differs, differs, waiting: 0, inec_only: 0, not_in: 0 },
  inec_in: 10,
  agents_in: 10,
  partial: false,
});

test("child areas sort by most differences or A to Z", () => {
  const kids = [child("Bassa", 2), child("Jos North", 9), child("Mangu", 2)];
  assert.deepEqual(sortChildren(kids, "differences").map((k) => k.name), ["Jos North", "Bassa", "Mangu"]);
  assert.deepEqual(sortChildren(kids, "name").map((k) => k.name), ["Bassa", "Jos North", "Mangu"]);
  assert.ok(countsAddUp(kids[0].counts, 10));
  assert.ok(!countsAddUp(kids[0].counts, 11));
});

test("ward units filter and their cards' figures", () => {
  const u = (status: WardUnit["status"], inec: number | null, agent: number | null): WardUnit => ({
    code: "31-05-01-001",
    name: "Unit",
    status,
    inec_valid: inec,
    agent_valid: agent,
  });
  const units = [u("differs", 412, 435), u("match", 388, 388), u("waiting", null, 301), u("inec_only", 276, null), u("not_in", null, null)];
  assert.equal(filterUnits(units, "all").length, 5);
  assert.deepEqual(filterUnits(units, "waiting").map((x) => x.status), ["waiting"]);
  assert.deepEqual(unitCardFigures(units[0]), { lead: "valid", inec: "412", agent: "435" });
  assert.deepEqual(unitCardFigures(units[2]), { lead: "party agents", inec: null, agent: "301" });
  assert.deepEqual(unitCardFigures(units[3]), { lead: "INEC", inec: "276", agent: null });
  assert.equal(unitCardFigures(units[4]), null);
});

test("the sign-in page's live link: the live host when set, else /live", async () => {
  const { liveSiteUrl } = await import("../src/lib/config/live.ts");
  assert.equal(liveSiteUrl(undefined), "/live");
  assert.equal(liveSiteUrl(""), "/live");
  assert.equal(liveSiteUrl("javascript:alert(1)"), "/live");
  assert.equal(liveSiteUrl("https://live.voteneering.ng/"), "https://live.voteneering.ng");
});

test("the room's confirm names the election", async () => {
  const { livePublishConfirm } = await import("../src/lib/elections/elections.ts");
  assert.match(livePublishConfirm("Presidential 2027", true), /Publish “Presidential 2027” on the public live site\?/);
  assert.match(livePublishConfirm("Presidential 2027", false), /Take “Presidential 2027” off the public live site\? It disappears at once/);
});

test("names another election day for the band's link", () => {
  assert.equal(
    otherDayLabel({ name: "Presidential & National Assembly", date: "2027-01-16" }),
    "Presidential & National Assembly · 16 Jan",
  );
  assert.equal(otherDayLabel({ name: "Governorship & State House of Assembly", date: "2027-02-06" }),
    "Governorship & State House of Assembly · 6 Feb");
  assert.equal(otherDayLabel({ name: "Odd day", date: "not a date" }), "Odd day");
});

test("an election tab keeps the area: this page first, then each level above it, then the front page", async () => {
  const { sameAreaRests } = await import("../src/lib/live/site.ts");
  const crumbs = [
    { name: "Nigeria", rest: "nigeria" },
    { name: "North Central", rest: "zone/NC" },
    { name: "Plateau", rest: "state/31" },
    { name: "Mikang", rest: "lga/31-12" },
  ];
  assert.deepEqual(sameAreaRests({ kind: "ward", rest: "ward/31-12-02", crumbs }),
    ["ward/31-12-02", "lga/31-12", "state/31", "zone/NC", "nigeria"]);
  assert.deepEqual(sameAreaRests({ kind: "unit", code: "31-12-02-006", crumbs: [...crumbs, { name: "Garkawa", rest: "ward/31-12-02" }] }),
    ["pu/31-12-02-006", "ward/31-12-02", "lga/31-12", "state/31", "zone/NC", "nigeria"]);
  assert.deepEqual(sameAreaRests({ kind: "area", rest: "nigeria", crumbs: [] }), ["nigeria"]);
});
