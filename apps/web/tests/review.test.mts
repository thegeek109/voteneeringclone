import assert from "node:assert/strict";
import test from "node:test";

import {
  changedKeys,
  comparisonRows,
  correctedNote,
  draftFrom,
  editBody,
  editProblem,
  latestAgentVersion,
  fieldNames,
  findingLabel,
  isSheetNote,
  parseQueueView,
  puHref,
  queueHref,
  queuePath,
  reasonProblem,
  rejectionReason,
  sortFindings,
  statusBadge,
  waitingFor,
  type OcrReading,
  type Version,
} from "../src/lib/review/review.ts";
import { puStatus } from "../src/lib/results/summary.ts";

const FIELDS = { registered: 812, accredited: 900, issued: 450, unused: 45, spoiled: 3, rejected: 7, valid: 395, used: 405 };

function version(): Version {
  return {
    id: "v1", version_number: 1, status: "flagged", status_label: "Flagged", figures_source: "agent_reported",
    figures: { fields: FIELDS, parties: [{ code: "PDP", votes: 190 }, { code: "APC", votes: 140 }, { code: "OTHERS", votes: 65 }] },
    sn: "3606", photo_id: "p1", ocr_reading_id: "o1", findings: [], submitted_by: "Agent", submitted_at: "", received_at: "",
    change_reason: null, on_ended_assignment: false,
  };
}

const OCR: OcrReading = {
  id: "o1", source: "ocr", label: "Read by the system", model: "fake", model_version: "1", read_at: "",
  fields: { ...FIELDS, accredited: 418, spoiled: null }, parties: [{ code: "PDP", votes: 190 }, { code: "APC", votes: 104 }],
  table_total: 395, sn: "3606", pu_code: null, unsure: ["party:APC"],
};

test("agent figures sit beside the system's reading in EC8A order, never mixed", () => {
  const { fields, parties } = comparisonRows(version(), OCR);
  assert.deepEqual(fields.map((r) => r.number), ["1", "2", "3", "4", "5", "6", "7", "8"]);
  assert.equal(fields[0].label, "Voters on the register");
  const accredited = fields[1];
  assert.equal(accredited.agent, 900);
  assert.equal(accredited.ocr, 418);
  assert.equal(accredited.differs, true);
  const spoiled = fields[4];
  assert.equal(spoiled.ocr, null);
  assert.equal(spoiled.differs, false); // not read is not a difference
  assert.deepEqual(parties.map((p) => [p.label, p.agent, p.ocr, p.unsure]), [
    ["PDP", 190, 190, false],
    ["APC", 140, 104, true],
    ["All other parties", 65, null, false],
  ]);
  // Without a reading, nothing differs.
  assert.ok(comparisonRows(version(), null).fields.every((r) => r.ocr === null && !r.differs));
});

test("findings: red flags first, field names in form terms", () => {
  const sorted = sortFindings([{ kind: "info" }, { kind: "ocr_difference" }, { kind: "red_flag" }, { kind: "check_failed" }]);
  assert.deepEqual(sorted.map((f) => f.kind), ["red_flag", "check_failed", "ocr_difference", "info"]);
  assert.equal(fieldNames(["registered", "accredited", "party:OTHERS"]), "1 Voters on the register, 2 Accredited voters, All other parties");
});

test("checked reads Checked on detail screens and Confirmed on dashboards", () => {
  assert.equal(statusBadge("checked").label, "Checked");
  assert.equal(puStatus({ status: "checked", status_label: "Checked" } as never).label, "Confirmed");
  assert.equal(puStatus({ status: "flagged", status_label: "Flagged" } as never).label, "Flagged");
});

test("reject and reopen need a reason", () => {
  assert.equal(reasonProblem("rejected", null, "note"), "Choose why you are rejecting it.");
  assert.equal(reasonProblem("rejected", "The figures are not from the sheet", "  "), "Add a note for the agent and the log.");
  assert.equal(reasonProblem("reopen", null, ""), "Say why you are reopening it.");
  assert.equal(reasonProblem("reopen", null, "Checked by mistake"), null);
  assert.equal(rejectionReason("This is the sheet for a different polling unit", " PU 007 sheet "),
    "This is the sheet for a different polling unit. PU 007 sheet");
  assert.equal(rejectionReason("Other (explain below)", "Torn sheet"), "Torn sheet");
  assert.match(reasonProblem("reopen", null, "x".repeat(501)) ?? "", /under 500/);
});

test("queue filters map to the API and back to the page URL", () => {
  assert.equal(queuePath({ election: "e1", view: "needs_review", redFlags: false }),
    "/results?election=e1&status=flagged%2Cawaiting_check");
  assert.equal(queuePath({ view: "all", redFlags: true, page: 2 }), "/results?red_flags=true&page=2");
  assert.equal(queueHref({ election: "e1", view: "needs_review", redFlags: true }), "/room/flags?election=e1&red_flags=1");
  assert.equal(queueHref({ view: "needs_review", redFlags: false }), "/room/flags");
  assert.equal(parseQueueView("rejected"), "rejected");
  assert.equal(parseQueueView("nonsense"), "needs_review");
  assert.equal(puHref("31-12-02-006", "e1"), "/room/pu?code=31-12-02-006&election=e1");
});

test("waiting time", () => {
  const t0 = Date.parse("2027-02-06T15:00:00Z");
  assert.equal(waitingFor("2027-02-06T14:48:00Z", t0), "12 min");
  assert.equal(waitingFor("2027-02-06T13:56:00Z", t0), "1 h 04");
  assert.equal(waitingFor("bad", t0), "—");
});


test("the queue can show reviewed results with findings added since the check", () => {
  assert.equal(
    queuePath({ election: "e1", view: "needs_review", redFlags: false, newSinceCheck: true }),
    "/results?election=e1&new_since_check=true",
  );
  assert.equal(queueHref({ election: "e1", view: "needs_review", redFlags: false, newSinceCheck: true }), "/room/flags?election=e1&new=1");
});

test("the queue can show results whose sheet could not be verified, with any status view", () => {
  assert.equal(
    queuePath({ election: "e1", view: "needs_review", redFlags: false, sheetNotVerified: true }),
    "/results?election=e1&status=flagged%2Cawaiting_check&sheet_not_verified=true",
  );
  assert.equal(queuePath({ view: "all", redFlags: false, sheetNotVerified: true }), "/results?sheet_not_verified=true");
  assert.equal(queueHref({ election: "e1", view: "all", redFlags: false, sheetNotVerified: true }), "/room/flags?election=e1&view=all&sheet=1");
});

test("sheet notes are labelled Sheet not verified; other findings by their kind", () => {
  for (const code of ["C8_PU_CODE_UNREAD", "C8_ELECTION_TYPE_UNREAD", "SHEET_NOT_READ"]) {
    assert.equal(isSheetNote({ code }), true);
    assert.equal(findingLabel({ code, kind: "info" }), "Sheet not verified");
  }
  assert.equal(findingLabel({ code: "C8_ELECTION_TYPE", kind: "check_failed" }), "Check failed");
  assert.equal(findingLabel({ code: "OCR_DIFF_UNSURE", kind: "info" }), "Note");
});

test("edit screen: boxes start at the version's figures and Save needs a change and a reason", () => {
  const v = version();
  const d = draftFrom(v);
  assert.equal(d.fields.accredited, "900");
  assert.equal(d.parties.APC, "140");
  assert.deepEqual(changedKeys(v, d), []);
  assert.equal(editProblem(v, d), "Nothing has changed yet.");
  const changed = { ...d, fields: { ...d.fields, accredited: "418" } };
  assert.deepEqual(changedKeys(v, changed), ["accredited"]);
  assert.equal(editProblem(v, changed), "Say why you are changing the figures.");
  const reasoned = { ...changed, reason: "  Sheet  says 418 " };
  assert.equal(editProblem(v, reasoned), null);
  const body = editBody(v, reasoned, "k1");
  assert.equal(body.version_id, "v1");
  assert.equal(body.idempotency_key, "k1");
  assert.equal(body.fields.accredited, 418);
  assert.equal(body.parties.PDP, 190);
  assert.equal(body.reason, "Sheet says 418");
  // An empty or out-of-range box blocks; a failed arithmetic check never does (it is not looked at here).
  assert.match(editProblem(v, { ...reasoned, parties: { ...reasoned.parties, PDP: "" } }) ?? "", /whole number/);
  assert.match(editProblem(v, { ...reasoned, parties: { ...reasoned.parties, PDP: "1000001" } }) ?? "", /whole number/);
});

test("a room correction is labelled with who and when; the agent's own version is found under it", () => {
  const agent = version();
  const room: Version = { ...version(), id: "v2", version_number: 2, source: "room_correction",
    source_label: "Corrected by situation room", submitted_by: "Ada Room", received_at: "2027-02-06T13:02:00Z" };
  assert.equal(correctedNote(agent, () => "x"), null);
  assert.equal(correctedNote(room, () => "6 Feb, 14:02"), "Corrected by situation room · Ada Room · 6 Feb, 14:02");
  assert.equal(latestAgentVersion({ versions: [agent, room] })?.id, "v1");
});

test("the queue address keeps an LGA or ward", () => {
  assert.equal(queueHref({ election: "e", view: "needs_review", redFlags: false, lga: "l1" }), "/room/flags?election=e&lga=l1");
  assert.equal(queueHref({ election: "e", view: "needs_review", redFlags: false, ward: "w1" }), "/room/flags?election=e&ward=w1");
});

test("only admins and super admins edit result figures (spec 8.21)", async () => {
  const { mayEditResults } = await import("../src/lib/review/review.ts");
  assert.ok(mayEditResults("admin") && mayEditResults("super_admin"));
  for (const role of ["coordinator", "legal", "executive", "agent"]) assert.ok(!mayEditResults(role), role);
});
