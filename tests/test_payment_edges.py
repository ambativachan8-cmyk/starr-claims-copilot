"""The exact rupee or day on which a rule starts to apply. Each case was found by breaking
the payment rules on purpose and seeing that no test noticed."""

import pytest

from app.combine import combine
from app.cover import second_opinion, unchecked_wait
from app.policy import limits_in_use, terms, wording
from app.rules import MIXED_ROOMS, adjudicate
from scripts.sample_policy import policy
from tests.test_rules import BILL, MEMBER, SUMMARY, decide, documents

# FAMILY pays a room of ₹6,000 a day here, so ₹10,000 pays room and nursing at 60%.
EYES = SUMMARY.replace("Pneumonia", "Cataract\nProcedure: Phaco with IOL, {}")


@pytest.mark.parametrize("operated, cap", [("right eye", 35000), ("both eyes", 70000)])
def test_the_cataract_cap_is_paid_once_per_operated_eye(operated, cap):
    bill = BILL.replace("5,000.00", "95,000.00").replace("29,500", "119,500")
    result = decide(bill, EYES.format(operated), Plan="FAMILY")
    assert (result.decision, result.payable_amount) == ("partial", cap)


@pytest.mark.parametrize(
    "pharmacy, gloves, decision",
    [("4,500.00", "1,500.00", "approve"), ("4,499.00", "1,501.00", "partial")],
)
def test_personal_items_up_to_five_percent_of_the_bill_still_mean_approve(
    pharmacy, gloves, decision
):
    bill = BILL.replace("Single", "ICU").replace("5,000.00", pharmacy)
    bill = bill.replace("Gloves 500.00", f"Gloves {gloves}").replace("29,500", "30,000")
    result = decide(bill, Plan="FAMILY")
    assert result.decision == decision
    assert result.payable_amount == 24000 + int(pharmacy.replace(",", "")[:4])


@pytest.mark.parametrize("start, decision", [("15", "partial"), ("16", "query")])
def test_a_listed_treatment_in_the_story_matters_until_the_last_waiting_day(
    start, decision
):
    summary = SUMMARY + "\nAdmitted for left knee replacement"
    assert decide(summary=summary, FirstPolicyStartDate=f"2024-06-{start}").decision == decision


@pytest.mark.parametrize(
    "out, rent, payable",
    [
        # Two nights at ₹10,000 against ₹5,000 a day, then the 10% co-pay.
        ("2026-06-17", "20,000.00", 15300),
        # One night at ₹20,000: room and nursing at a quarter.
        ("2026-06-16", "20,000.00", 9900),
        # In and out on one day counts as one day of rent.
        ("2026-06-15", "20,000.00", 9900),
    ],
)
def test_a_bill_without_a_daily_rate_uses_the_nights_stayed(out, rent, payable):
    bill = BILL.replace("Room: Single @ Rs 10,000/day x 2\n", "")
    bill = bill.replace("2026-06-17", out)
    result = decide(bill, SUMMARY.replace("2026-06-17", out))
    assert result.payable_amount == payable


@pytest.mark.parametrize(
    "born, payable",
    [("1965-06-16", 500000), ("1965-06-15", 450000)],
)
def test_the_sum_insured_is_the_ceiling_and_the_co_pay_comes_after_it(born, payable):
    # Room 10,000 + nursing 2,000 + pharmacy 6,00,000 is above the sum insured of 5,00,000.
    bill = BILL.replace("5,000.00", "600,000.00").replace("29,500", "624,500")
    result = decide(bill, DateOfBirth=born)
    # Which comes first is not settled by the policy, so an officer chooses when both apply.
    decision = "query" if payable == 450000 else "partial"
    assert (result.decision, result.payable_amount) == (decision, payable)


def test_half_a_rupee_rounds_up_on_each_reduced_line():
    # Nursing 4,001 at half is 2,000.50.
    bill = BILL.replace("4,000.00", "4,001.00").replace("29,500", "29,501")
    assert decide(bill, DateOfBirth="1965-06-16").payable_amount == 17001


def trace_of(bill=BILL, wording=None, **changes):
    member = MEMBER | changes
    data = combine(documents(bill, SUMMARY), member, {})
    return adjudicate(data, member, wording or policy(member["Plan"]))[1]


def test_every_line_names_its_own_clause_and_reason():
    trace = trace_of()
    room, nursing, pharmacy, gloves = trace["lines"]
    assert room["codes"] == ["4.1", "6.1"] and "plan allows ₹5,000" in room["reason"]
    assert nursing["codes"] == ["4.1", "4.2", "6.1"] and "50.0%" in nursing["reason"]
    assert pharmacy["codes"] == ["2.1", "4.2", "6.1"]
    assert pharmacy["reason"] == (
        "Unaffected by room cap. ₹5,000 × 90.0% after the co-pay"
    )
    assert gloves["codes"] == ["5.1"] and gloves["reason"] == "Excluded item"
    assert trace["why"] == (
        "Inpatient claim. Reduced for: room above the plan limit, co-pay 10% at age 61, items not covered"
    )
    # Within every limit nothing is said about a cut that did not happen.
    trace = trace_of(BILL.replace("Single", "ICU"), Plan="FAMILY")
    assert trace["lines"][1]["codes"] == ["2.1"] and "cap" not in str(trace["lines"])
    assert trace["why"].endswith("₹500 of personal items is not covered")


def test_two_different_rooms_above_their_limits_need_an_officer():
    rooms = "ICU (1 days @ Rs 14,000) 14,000.00\nWard bed (1 days @ Rs 6,000) 6,000.00"
    bill = BILL.replace("Room: Single @ Rs 10,000/day x 2\n", "")
    trace = trace_of(bill.replace("Room rent 20,000.00", rooms))
    assert MIXED_ROOMS in trace["issues"]


def test_the_wording_of_another_plan_pays_nothing():
    trace = trace_of(wording=policy("SENIOR"))
    assert "Verify policy wording and plan" in trace["issues"]
    assert not any(line["payable"] for line in trace["lines"])


def test_a_clause_missing_from_the_policy_is_a_missing_citation():
    wording = policy()
    del wording["clauses"]["2.1"]
    assert "Missing citation" in trace_of(wording=wording)["issues"]


@pytest.mark.parametrize("start, waiting", [("2024-06-15", False), ("2024-06-16", True)])
def test_the_model_is_asked_about_the_long_wait_only_while_it_runs(start, waiting):
    member, terms = MEMBER | dict(FirstPolicyStartDate=start), policy()["terms"]
    fields = dict(admission_date="2026-06-15")
    assert bool(unchecked_wait(fields, member, terms)) == waiting
    words = dict(policy="knee replacement", record="TKR")
    care = {"3.1": {}, "3.2": words}
    found = second_opinion(care, None, fields, "Pneumonia", member, terms)
    assert bool(found) == waiting
    assert unchecked_wait(fields, None, terms) == []
    assert unchecked_wait(dict(admission_date=None), member, terms) == []


@pytest.mark.parametrize("start, waiting", [("2026-05-16", False), ("2026-05-17", True)])
def test_the_model_can_question_the_first_thirty_days_only_while_they_run(start, waiting):
    member, terms = MEMBER | dict(FirstPolicyStartDate=start), policy()["terms"]
    fields = dict(admission_date="2026-06-15")
    # The rules saw an accident and the model did not.
    found = second_opinion({}, None, fields, "Fall at home", member, terms)
    assert bool(found) == waiting


def test_two_eyes_below_both_caps_pay_what_was_billed_and_no_more():
    # Room 12,000 + nursing 2,400 + pharmacy 45,000 is above one cap and below two.
    bill = BILL.replace("5,000.00", "45,000.00").replace("29,500", "69,500")
    assert decide(bill, EYES.format("both eyes"), Plan="FAMILY").payable_amount == 59400


def test_an_unreadable_diagnosis_is_never_a_denial():
    blank = SUMMARY.replace("Diagnosis: Pneumonia", "~~ ~~")
    result = decide(summary=blank, FirstPolicyStartDate="2026-06-01")
    assert (result.decision, result.payable_amount) == ("query", 15300)


def test_a_room_without_a_rate_or_a_discharge_date_needs_an_officer():
    bill = BILL.replace("Room: Single @ Rs 10,000/day x 2\n", "")
    bill = bill.replace("Discharged: 2026-06-17\n", "")
    summary = SUMMARY.replace("\nDate of discharge: 2026-06-17", "")
    data = combine(documents(bill, summary), MEMBER, {})
    assert "Verify room rate × days" in adjudicate(data, MEMBER, policy())[1]["issues"]


def test_a_fraud_flag_cites_the_clause_on_wrong_papers():
    forged = trace_of(BILL.replace("29,500", "45,500"))
    assert "7.4" in forged["needed"] and "7.4" not in trace_of()["needed"]


def test_the_model_reading_cataract_surgery_points_at_its_cap():
    fields, terms = dict(admission_date="2030-01-01"), policy()["terms"]
    care = {"3.2": dict(policy="cataract", record="lens removal")}
    found = second_opinion(care, None, fields, "Lens removal", MEMBER, terms)
    assert any("4.3" in point for point in found)


def test_a_percentage_limit_is_shown_as_the_percentage():
    room = (
        "Room rent is payable up to 1.5% of the Sum Insured per day for a normal room "
        "and INR 9,000 per day for ICU."
    )
    found, unfamiliar = terms({"4.1": dict(text=room)})
    limits = limits_in_use(dict(terms=found, unfamiliar=unfamiliar))
    assert limits["Normal room, per day"] == ("4.1", 1.5)
    assert limits["ICU, per day"] == ("4.1", 9000)
    assert limits["Cataract, per eye"] == ("4.3", None)  # this policy has no such clause


@pytest.mark.parametrize("plan", ["../SMART", "SMART/..", ""])
def test_a_plan_name_cannot_point_at_another_file(tmp_path, plan):
    with pytest.raises(ValueError, match="Unknown plan"):
        wording(tmp_path, plan)
