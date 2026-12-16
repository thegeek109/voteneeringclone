"""The INEC comparison rules (no database): every status, ties, S/N-only
differences and unsure values."""

import uuid

from app.models.inec import ComparisonStatus
from app.services.inec import AgentSide, IrevSide, compare

ORDER = ["ADC", "APC", "LP", "NDC", "PDP", "OTHERS"]
FIELDS = {"registered": 812, "accredited": 412, "issued": 450, "unused": 45,
          "spoiled": 3, "rejected": 7, "valid": 395, "used": 405}
PARTIES = {"ADC": 12, "APC": 140, "LP": 20, "NDC": 8, "PDP": 190, "OTHERS": 25}


def agent(fields=None, parties=None, sn="3606"):
    return AgentSide(uuid.uuid4(), {**FIELDS, **(fields or {})}, {**PARTIES, **(parties or {})},
                     list(ORDER), sn)


def irev(fields=None, parties=None, sn="3606", table_total=395, unsure=(), typed=False,
         drop=()):
    f = {**FIELDS, **(fields or {})}
    p = {**PARTIES, **(parties or {})}
    for key in drop:
        f.pop(key, None)
        p.pop(key, None)
    return IrevSide(uuid.uuid4(), f, p, table_total, sn, frozenset(unsure), typed)


def status(a, i):
    return compare(a, i).status


def test_every_line_the_same_is_a_match():
    out = compare(agent(), irev())
    assert out.status == ComparisonStatus.MATCH
    assert out.differing_lines == 0
    # S/N, 8 fields, 6 party rows, the total under the table.
    assert len(out.lines) == 16
    assert [ln["label"] for ln in out.lines][:2] == ["S/N on the sheet", "Voters on the register"]
    assert out.lines[-1]["label"] == "Total under the party table"


def test_one_figure_off_by_one_differs():
    out = compare(agent(), irev(fields={"rejected": 8}))
    assert out.status == ComparisonStatus.DIFFERS
    assert out.differing_lines == 1
    line = next(ln for ln in out.lines if ln["key"] == "rejected")
    assert (line["agent"], line["irev"], line["difference"]) == (7, 8, 1)
    assert "Rejected ballots 7 vs 8 (+1)" in out.summary


def test_only_the_sn_differs():
    out = compare(agent(sn="3611"), irev(sn="3618"))
    assert out.status == ComparisonStatus.DIFFERS
    assert out.differing_lines == 1
    assert out.max_difference == 0
    assert "S/N 3611 vs 3618" in out.summary


def test_sn_written_differently_is_the_same_sn():
    assert status(agent(sn="03606"), irev(sn="3606 ")) == ComparisonStatus.MATCH


def test_agent_without_sn_differs_from_one_on_irev():
    assert status(agent(sn=None), irev(sn="3606")) == ComparisonStatus.DIFFERS


def test_the_party_in_front_changes():
    out = compare(agent(), irev(parties={"PDP": 160, "APC": 170}))
    assert out.status == ComparisonStatus.LEADER_CHANGES
    assert (out.leader_agent, out.leader_irev) == (["PDP"], ["APC"])
    assert out.summary.startswith("Leader: PDP on our sheet, APC on IReV.")
    assert "30 votes moved from PDP to APC on INEC's copy." in out.summary


def test_a_tie_broken_differently_is_a_leader_change():
    tie = {"PDP": 165, "APC": 165}
    assert status(agent(parties=tie), irev(parties={"PDP": 166, "APC": 164})) == ComparisonStatus.LEADER_CHANGES
    # A tie on IReV that was a clear lead on our sheet.
    assert status(agent(), irev(parties={"PDP": 165, "APC": 165})) == ComparisonStatus.LEADER_CHANGES


def test_the_same_tie_on_both_is_not_a_leader_change():
    tie = {"PDP": 165, "APC": 165}
    assert status(agent(parties=tie), irev(parties=tie)) == ComparisonStatus.MATCH
    out = compare(agent(parties=tie), irev(parties=tie, fields={"spoiled": 4}))
    assert out.status == ComparisonStatus.DIFFERS
    assert out.leader_agent == out.leader_irev == ["APC", "PDP"]


def test_all_other_parties_is_never_the_leader():
    big_others = {"OTHERS": 500}
    out = compare(agent(parties=big_others), irev(parties=big_others))
    assert out.leader_agent == ["PDP"]


def test_leader_change_wins_over_unclear_only_when_read():
    # An unsure value makes it unclear even if the leader seems to change.
    out = compare(agent(), irev(parties={"PDP": 160, "APC": 170}, unsure={"party:APC"}))
    assert out.status == ComparisonStatus.IREV_UNCLEAR


def test_an_unsure_value_is_unclear():
    out = compare(agent(), irev(unsure={"accredited"}))
    assert out.status == ComparisonStatus.IREV_UNCLEAR
    assert "could not read 1 figure" in out.summary
    assert next(ln for ln in out.lines if ln["key"] == "accredited")["unsure"] is True


def test_an_unsure_sn_or_table_total_is_unclear():
    assert status(agent(), irev(unsure={"sn"})) == ComparisonStatus.IREV_UNCLEAR
    assert status(agent(), irev(unsure={"table_total"})) == ComparisonStatus.IREV_UNCLEAR


def test_a_missing_value_is_unclear():
    assert status(agent(), irev(drop=("LP",))) == ComparisonStatus.IREV_UNCLEAR
    assert status(agent(), irev(sn=None)) == ComparisonStatus.IREV_UNCLEAR
    assert status(agent(), irev(table_total=None)) == ComparisonStatus.IREV_UNCLEAR


def test_unsure_does_not_count_when_a_person_typed_it():
    out = compare(agent(), irev(unsure={"accredited"}, typed=True))
    assert out.status == ComparisonStatus.MATCH
    assert status(agent(), irev(fields={"valid": 396}, unsure={"valid"}, typed=True)) == ComparisonStatus.DIFFERS


def test_an_image_stored_but_not_read_yet_is_being_read():
    out = compare(agent(), IrevSide(None))
    assert out.status == ComparisonStatus.READING_IREV
    assert out.status not in (ComparisonStatus.NOT_ON_IREV, ComparisonStatus.IREV_UNCLEAR)
    assert out.lines == [] and out.differing_lines == 0
    assert "reading" in out.summary


def test_the_table_total_is_compared_with_the_agents_line_7():
    out = compare(agent(), irev(table_total=400))
    assert out.status == ComparisonStatus.DIFFERS
    line = out.lines[-1]
    assert (line["agent"], line["irev"], line["difference"]) == (395, 400, 5)


def test_agent_only_is_not_on_irev_and_irev_only_is_no_agent_result():
    assert status(agent(), None) == ComparisonStatus.NOT_ON_IREV
    out = compare(None, irev(), party_order=ORDER)
    assert out.status == ComparisonStatus.NO_AGENT_RESULT
    assert all(ln["agent"] is None and not ln["differs"] for ln in out.lines)
    assert compare(None, None) is None


def test_biggest_difference_is_kept_for_sorting():
    out = compare(agent(), irev(parties={"APC": 181, "LP": 21}, fields={"valid": 437}, table_total=437))
    assert out.max_difference == 42
    assert out.differing_lines == 4


def test_a_line_a_person_could_not_read_keeps_the_unit_unclear():
    out = compare(agent(), irev(drop=("APC",), typed=True))
    assert out.status == ComparisonStatus.IREV_UNCLEAR
    assert [ln["key"] for ln in out.lines if ln["cant_read"]] == ["APC"]
    assert "could not be read" in out.summary
    # Read by the system, a blank is "not read", not "can't read".
    assert not any(ln["cant_read"] for ln in compare(agent(), irev(drop=("APC",))).lines)
