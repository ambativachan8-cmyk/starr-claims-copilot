"""A revised policy is followed when the rules know the sentence, and stops when they do not."""

import pytest

from app.policy import limits_in_use, terms
from app.vocabulary import payable_kind
from tests.test_rules import BILL, SUMMARY, decide
from scripts.sample_policy import policy

AT_67 = dict(DateOfBirth="1959-01-01", Plan="SENIOR")
PLAIN = """FINAL BILL
Bill No: Z9
Patient: Example Person
Admitted: 2026-06-15
Discharged: 2026-06-17
Particulars Amount
Pharmacy 6,000.00
Diagnostics 4,000.00
TOTAL 10,000.00"""
YOUNG = SUMMARY.replace("Age: 61\n", "")
FROM_70 = "A co-payment of 20% applies when the insured person is aged 70 or above at admission."


def test_a_copay_from_70_is_not_taken_at_67():
    """An earlier build still paid 8,000, because it only looked for the 20 in the clause."""
    revised = {"6.1": FROM_70}
    paid = decide(PLAIN, YOUNG, reworded=revised, **AT_67)
    assert (paid.decision, paid.payable_amount) == ("approve", 10000)
    older = AT_67 | dict(DateOfBirth="1956-06-15")  # 70 on the day of admission
    assert decide(PLAIN, YOUNG, reworded=revised, **older).payable_amount == 8000
    assert decide(PLAIN, YOUNG, **AT_67).payable_amount == 8000


@pytest.mark.parametrize(
    "changes, amount",
    [
        ({"6.1": "A co-payment of 15% applies to every claim."}, 14450),
        ({"6.1": "No co-payment applies."}, 17000),
        ({"6.1": "A co-payment of 10% applies when the insured is older than 61."}, 17000),
        (
            {
                "4.1": "Room rent is payable up to INR 8,000 per day for a normal room and "
                "2% of the sum insured per day for ICU."
            },
            21780,
        ),
    ],
)
def test_changed_numbers_come_from_the_policy(changes, amount):
    paid = decide(reworded=changes)
    assert (paid.decision, paid.payable_amount) == ("partial", amount)


@pytest.mark.parametrize(
    "changes",
    [
        {"6.1": "A co-payment of 10%, up to INR 500, applies to every claim."},
        {"6.1": "A co-payment of 10% applies to planned admissions from the age of 61."},
        {"6.1": "The co-payment of 10% no longer applies."},
        {"6.1": None},
        {"6.2": "A deductible of INR 5,000 applies to every claim."},
        {"5.1": "The following are not payable: toiletries, gloves unless used in theatre."},
        {"5.3": "Treatment of varicose veins is excluded."},
    ],
)
def test_a_sentence_the_rules_do_not_know_reaches_an_officer(changes):
    assert decide(reworded=changes).decision == "query"


def test_an_unknown_clause_stops_only_the_claims_it_touches():
    strange = {"4.3": "Cataract surgery is paid at the network tariff."}
    assert decide(reworded=strange).decision == "partial"
    cataract = SUMMARY.replace("Pneumonia", "Cataract right eye")
    assert decide(summary=cataract, reworded=strange).decision == "query"
    # Whatever the co-pay says, nothing is payable in the first 30 days.
    denied = decide(FirstPolicyStartDate="2026-06-01", reworded={"6.1": None})
    assert denied.decision == "reject"


def test_waiting_times_and_the_listed_treatments_come_from_the_policy():
    listed = policy()["clauses"]["3.2"]["text"]
    gall = SUMMARY.replace("Pneumonia", "Gall stones")
    cataract = SUMMARY.replace("Pneumonia", "Cataract right eye")
    early = dict(FirstPolicyStartDate="2024-01-01")
    assert decide(summary=gall, **early).decision == "partial"
    added = {"3.2": listed.replace("hysterectomy", "hysterectomy, gall stones")}
    recent = dict(FirstPolicyStartDate="2025-01-01")
    assert decide(summary=gall, reworded=added, **recent).decision == "reject"
    longer = {"3.2": listed.replace("24 months", "36 months")}
    assert decide(summary=cataract, **early).decision == "partial"
    assert decide(summary=cataract, reworded=longer, **early).decision == "reject"
    dropped = {"3.2": listed.replace("cataract, ", "")}
    assert decide(summary=cataract, reworded=dropped, **recent).decision == "partial"


def test_the_item_list_comes_from_the_policy():
    items = policy()["terms"]["items"]
    assert payable_kind("Physiotherapy 3 sittings", items) == "unknown"
    added = [*items, "physiotherapy charges"]
    assert payable_kind("Physiotherapy 3 sittings", added) == "excluded"
    # Leaving the list does not prove that clause 2.1 covers it.
    assert payable_kind("Surgical gloves", items) == "excluded"
    assert payable_kind("Surgical gloves", [i for i in items if i != "gloves"]) == "unknown"
    assert decide(BILL, reworded={"5.1": None}).decision == "query"


def test_the_model_is_asked_about_a_clause_the_rules_cannot_read():
    capped = policy(changes={"6.1": "A co-payment of 10%, up to INR 500, applies."})
    assert limits_in_use(capped)["Co-pay"] == ("6.1", None)
    assert terms({})[0] == {} and "6.1" in terms({})[1]
