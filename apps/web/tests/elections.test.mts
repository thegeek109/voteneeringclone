import assert from "node:assert/strict";
import { test } from "node:test";
import {
  areaStatus,
  candidateText,
  dayBody,
  dayFormProblem,
  dayWindow,
  ELECTION_TYPES,
  fromLagosInput,
  parsePartiesText,
  partiesText,
  pathText,
  reasonProblem,
  toLagosInput,
} from "../src/lib/elections/elections.ts";

test("the day's times read in Lagos time, with the date when it is not the day itself", () => {
  const w = dayWindow({
    date: "2027-01-16",
    starts_at: "2027-01-16T06:00:00Z", // 07:00 Lagos
    late_at: "2027-01-16T08:00:00Z",
    ends_at: "2027-01-17T11:00:00Z", // next day 12:00 Lagos
  });
  assert.deepEqual(w, { checkIn: "07:00", late: "09:00", close: "Sun 17 Jan 12:00" });
});

test("every area status has a text label", () => {
  assert.deepEqual(areaStatus({ no_election: false, left_out: false }), { label: "In the election", tone: "ok" });
  assert.deepEqual(areaStatus({ no_election: false, left_out: true }), { label: "Left out", tone: "warning" });
  assert.deepEqual(areaStatus({ no_election: true, left_out: false }), { label: "No election on this day", tone: "none" });
});

test("candidate counts read as words", () => {
  assert.equal(candidateText(15), "15 candidates");
  assert.equal(candidateText(1), "1 candidate");
  assert.equal(candidateText(null), null);
});

test("leaving an area out needs a reason", () => {
  assert.match(reasonProblem("  ") ?? "", /Say why/);
  assert.equal(reasonProblem("INEC postponed it"), null);
  assert.match(reasonProblem("x".repeat(501)) ?? "", /500/);
});

test("the party list is one party per line, in ballot order", () => {
  const { parties, problems } = parsePartiesText("A Accord\nadc, African Democratic Congress\n\nAPC - All Progressives Congress");
  assert.deepEqual(problems, []);
  assert.deepEqual(parties.map((p) => p.code), ["A", "ADC", "APC"]);
  assert.equal(parties[1].name, "African Democratic Congress");
  assert.equal(partiesText(parties).split("\n")[2], "APC All Progressives Congress");
  assert.match(parsePartiesText("PDP x\nPDP y").problems[0], /twice/);
  assert.match(parsePartiesText("OTHERS x\nPDP y").problems[0], /All other parties/);
  assert.match(parsePartiesText("PDP Peoples").problems[0], /two parties/);
});

test("date-time inputs are Lagos time", () => {
  assert.equal(toLagosInput("2027-01-16T06:00:00Z"), "2027-01-16T07:00");
  assert.equal(fromLagosInput("2027-01-17T12:00"), "2027-01-17T12:00:00+01:00");
  assert.equal(fromLagosInput("17/01/2027"), null);
});

test("a day needs a name and a date, and its times in order", () => {
  const ok = { name: "Rerun", date: "2027-03-13", startsAt: "", lateAt: "", endsAt: "" };
  assert.equal(dayFormProblem(ok), null);
  assert.deepEqual(dayBody(ok), { name: "Rerun", date: "2027-03-13" });
  assert.match(dayFormProblem({ ...ok, name: " " }) ?? "", /name/);
  assert.match(dayFormProblem({ ...ok, startsAt: "2027-03-13T12:00", endsAt: "2027-03-13T07:00" }) ?? "", /close after/);
  assert.match(dayFormProblem({ ...ok, startsAt: "2027-03-13T07:00", lateAt: "2027-03-13T06:00" }) ?? "", /late/);
});

test("the five election types, in INEC's order, and an area path", () => {
  assert.deepEqual(ELECTION_TYPES.map((t) => t.label), [
    "Presidential", "Senate", "House of Representatives", "Governorship", "State House of Assembly",
  ]);
  assert.equal(pathText([{ level: "nigeria", label: "Nigeria" }, { level: "state", label: "State" }]), "Nigeria › State");
});

test("B1: day-hour warnings, never blocking", async () => {
  const { dayFormWarnings, dayFormProblem } = await import("../src/lib/elections/elections.ts");
  const before = new Date("2027-01-01T00:00:00Z");
  const base = { name: "Governorship", date: "2027-02-06", startsAt: "", lateAt: "", endsAt: "" };
  assert.deepEqual(dayFormWarnings(base, before), []); // defaults: 06:00, 09:00, next day 12:00
  assert.deepEqual(dayFormWarnings({ ...base, date: "" }, before), []);
  const late = dayFormWarnings({ ...base, startsAt: "2027-02-06T15:00", lateAt: "2027-02-06T16:00" }, before);
  assert.equal(late.length, 1);
  assert.match(late[0], /Check-in opens at 15:00, after voting closes \(14:30\)/);
  const early = dayFormWarnings({ ...base, endsAt: "2027-02-06T11:00" }, before);
  assert.ok(early.some((w) => /Results close at 11:00, before voting closes/.test(w)));
  assert.ok(early.some((w) => /Only 5 hours from check-in to results close/.test(w)));
  const short = dayFormWarnings({ ...base, startsAt: "2027-02-06T13:00", lateAt: "2027-02-06T13:30", endsAt: "2027-02-06T18:30" }, before);
  assert.deepEqual(short, ["Only 5 hours 30 minutes from check-in to results close. A day usually needs at least 6 hours."]);
  const past = dayFormWarnings(base, new Date("2027-02-08T00:00:00Z"));
  assert.match(past[0], /Results close at Sun 7 Feb 12:00, which has already passed/);
  // Warnings never stop the save: dayFormProblem stays null for every case above.
  assert.equal(dayFormProblem({ ...base, startsAt: "2027-02-06T15:00", lateAt: "2027-02-06T16:00" }), null);
  // A late time before check-in stays an error, as the server refuses it.
  assert.match(dayFormProblem({ ...base, startsAt: "2027-02-06T08:00", lateAt: "2027-02-06T07:00" })!, /late time must be after/);
});
