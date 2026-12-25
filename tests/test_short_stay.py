"""Clause 1.1: a stay whose printed times prove less than 24 hours goes to an officer."""

import copy

import pytest

from app.combine import combine
from app.extract import parse
from app.rules import adjudicate
from tests.test_rules import MEMBER, documents, policy

REASON = "Check clause 1.1"


def papers(came, left, illness="Dengue fever", extra=""):
    stay = f"Date of admission: {came}\nDate of discharge: {left}"
    who = "Name: Example Person\nAge: 61"
    return (
        f"FINAL BILL\nBill No: Z9\n{who}\n{stay}\nParticulars Amount\nPharmacy 5,000.00\n"
        "Blood test 1,350.00\nTOTAL 6,350.00",
        f"DISCHARGE SUMMARY\n{who}\nDiagnosis: {illness}\n{stay}\n{extra}",
    )


def settle(docs, **changes):
    member = MEMBER | changes
    bundle = combine(copy.deepcopy(docs), member, {})
    return adjudicate(bundle, member, policy(member["Plan"]))


def reasons(trace):
    return [issue for issue in trace["issues"] if REASON in issue]


def held(came, left, **options):
    result, trace = settle(documents(*papers(came, left, **options)))
    return result, reasons(trace)


def plain(came="2026-06-15", left="2026-06-16", **options):
    result, found = held(came, left, **options)
    assert not found
    return result


@pytest.mark.parametrize(
    "came, left",
    [
        ("2026-06-15 18:20", "2026-06-16 13:20"),
        ("15/06/2026 6:20 pm", "16/06/2026 1:20 pm"),
        ("15-06-2026 at 6.20 P.M.", "16-06-2026 at 1.20 p.m."),
        ("15 Jun 2026, 18:20:00 hrs", "16 Jun 2026, 13:20:00 hrs"),
        ("15-Jun-2026 Time: 18:20", "16-Jun-2026 Time: 13:20"),
    ],
)
def test_19_hours_go_to_an_officer_with_the_same_amount(came, left):
    result, found = held(came, left)
    before = plain()
    assert before["decision"] in ("approve", "partial")
    assert result["decision"] == "query"
    assert result["payable_amount"] == before["payable_amount"] > 0
    assert not result["fraud_flags"]
    assert found == [
        "Check clause 1.1: hospitalisation needs 24 hours in a row. The printed times, "
        "18:20 to 13:20 the next day, show 19 h 00 min"
    ]


def test_the_desk_can_quote_the_clause():
    _, trace = settle(documents(*papers("2026-06-15 18:20", "2026-06-16 13:20")))
    assert "1.1" in trace["needed"] and "24 consecutive hours" in trace["policy"]["clauses"]["1.1"]["text"]


@pytest.mark.parametrize("left, short", [("18:19", True), ("18:20", False), ("18:21", False)])
def test_exactly_24_hours_is_enough(left, short):
    result, found = held("2026-06-15 18:20", f"2026-06-16 {left}")
    assert bool(found) == short
    assert result["decision"] == ("query" if short else plain()["decision"])


@pytest.mark.parametrize(
    "came, left",
    [
        ("2026-06-15", "2026-06-16"),
        ("2026-06-15 18:20", "2026-06-16"),
        ("2026-06-15", "2026-06-16 13:20"),
        ("2026-06-15 18:20", "2026-06-16 00:00"),  # software prints this for "not entered"
    ],
)
def test_a_missing_time_changes_nothing(came, left):
    assert plain(came, left) == plain()


@pytest.mark.parametrize(
    "came, left",
    [
        ("2026-06-15 6:20", "2026-06-16 1:20"),  # morning or evening?
        ("2026-06-15 6:20 pm", "2026-06-16 1:20"),
        ("2026-06-15 18:20", "2026-06-16 1:2O"),
        ("2026-06-15 18:20", "2026-06-16 11:40 pn"),
        ("2026-06-15 18:20", "2026-06-16 13:75"),
        ("2026-06-15 18:20 am", "2026-06-16 13:20"),
        ("2026-06-15 18.20", "2026-06-16 13.20"),
    ],
)
def test_an_unclear_time_changes_nothing(came, left):
    assert plain(came, left) == plain()


@pytest.mark.parametrize("smudged", ["row", "word"])
def test_a_smudged_time_changes_nothing(smudged):
    docs = []
    for page, text in enumerate(papers("2026-06-15 18:20", "2026-06-16 13:20")):
        rows = [dict(text=line, y=1, h=5, confidence=98) for line in text.splitlines()]
        for row in rows:
            if "13:20" in row["text"]:
                words = [(word, 40 if ":20" in word else 97) for word in row["text"].split()]
                row |= dict(confidence=60) if smudged == "row" else dict(sure=words)
        docs.append(parse(rows, page))
    result, trace = settle(docs)
    assert not reasons(trace) and result["decision"] == plain()["decision"]


def test_a_24_hour_clock_elsewhere_settles_a_morning_time():
    assert held("2026-06-15 18:20", "2026-06-16 09:30")[1]


def test_times_with_their_own_label_count():
    extra = "Time of admission: 6:20 pm\nDischarge time: 1:20 pm"
    assert held("2026-06-15", "2026-06-16", extra=extra)[1]


def test_two_pages_that_disagree_give_the_longest_stay():
    bill, _ = papers("2026-06-15 18:20", "2026-06-16 13:20")
    _, summary = papers("2026-06-15 18:20", "2026-06-16 19:00")
    assert not reasons(settle(documents(bill, summary))[1])


def test_two_nights_are_never_short():
    plain("2026-06-15 18:20", "2026-06-17 09:00")


@pytest.mark.parametrize("illness", ["Cataract, right eye", "Senile cataract"])
def test_a_one_night_cataract_is_left_to_clause_4_3(illness):
    timed = plain("2026-06-15 18:20", "2026-06-16 13:20", illness=illness)
    assert timed == plain(illness=illness) and timed["decision"] != "query"


def test_2027_day_care_is_left_alone():
    extra = "Procedure: Chemotherapy\nAdmission type: Day care"
    days = dict(illness="Carcinoma of the colon", extra=extra)
    timed = plain("2027-02-15 18:20", "2027-02-16 13:20", **days)
    assert timed["claim_type"] == "daycare"
    assert timed == plain("2027-02-15", "2027-02-16", **days)
    # The same short stay without day care is an ordinary admission.
    result, found = held("2027-02-15 18:20", "2027-02-16 13:20")
    assert found and result["claim_type"] == "inpatient"


def test_a_claim_denied_for_another_reason_stays_denied():
    start = dict(FirstPolicyStartDate="2026-06-01")
    result, trace = settle(documents(*papers("2026-06-15 18:20", "2026-06-16 13:20")), **start)
    assert result["decision"] == "reject" and not reasons(trace)
