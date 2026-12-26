"""Amounts that add up but are still wrong must reach an officer, never a payment."""

import pytest

from app.readings import unclear
from tests.test_rules import BILL, SUMMARY, decide
from tests.test_vision import LINES, TRANSCRIPT, second

COLUMNS = BILL.replace(
    "Nursing charges 4,000.00", "Nursing charges 2 2,000.00 4,000.00"
)


def test_a_misread_amount_that_still_balances_is_caught_by_quantity_times_rate():
    assert decide(COLUMNS).payable_amount == 15300
    assert decide(COLUMNS).decision == "partial"
    both = COLUMNS.replace(" 4,000.00", " 9,000.00").replace("29,500", "34,500")
    assert decide(both).decision == "query"
    swapped = COLUMNS.replace(" 4,000.00", " 6,000.00")
    assert decide(swapped.replace("5,000.00", "3,000.00")).decision == "query"


@pytest.mark.parametrize(
    "after, decision",
    [
        ("Rebate 2,000.00\nNET PAYABLE 27,500.00", "query"),
        ("Package adjustment 2,000.00\nNET PAYABLE 27,500.00", "query"),
        ("Advance paid 2,000.00\nNET PAYABLE 27,500.00", "partial"),
        ("NET PAYABLE 29,500.00", "partial"),
    ],
)
def test_a_reduction_after_the_total_has_many_names(after, decision):
    assert decide(f"{BILL}\n{after}").decision == decision


@pytest.mark.parametrize(
    "diagnosis, decision",
    [
        ("Cataract right eye", "partial"),
        ("Cataract both eyes", "query"),
        ("Bilateral cataract", "query"),
        ("Bilateral cataract\nProcedure: Phaco with IOL right eye", "query"),
        ("Cataract\nProcedure: Phaco with IOL, both eyes", "partial"),
        ("Pneumonia, old cataract surgery", "query"),
    ],
)
def test_the_cap_per_eye_needs_to_know_the_eye(diagnosis, decision):
    bill = BILL.replace("5,000.00", "95,000.00").replace("29,500", "119,500")
    summary = SUMMARY.replace("Pneumonia", diagnosis)
    assert decide(bill, summary, Plan="FAMILY").decision == decision


def test_the_model_cannot_bend_an_amount_to_fit_a_forged_total():
    forged = BILL.replace("Pharmacy 5,000.00", "Pharmacy 5,0#0.x")
    forged = forged.replace("29,500", "39,500")
    bent = [*LINES[:2], dict(label="Pharmacy", amount=15000), LINES[3]]
    data = second(forged, TRANSCRIPT | dict(lines=bent, total="39,500.00"))
    assert data["issues"] == [unclear("The bill amount for Pharmacy", dict(page=0))]


def test_paise_seen_only_by_the_model_need_review():
    smudged = BILL.replace("Pharmacy 5,000.00", "Pharmacy 5,0#0.x")
    lines = [*LINES[:2], dict(label="Pharmacy", amount="5,000.50"), LINES[3]]
    data = second(smudged, TRANSCRIPT | dict(lines=lines))
    assert "Fractional line requires paise review" in data["issues"]


def test_an_unreadable_page_does_not_drop_the_co_pay():
    blank = SUMMARY.replace("Diagnosis: Pneumonia", "~~ ~~")
    known_age = decide(summary=blank)
    assert known_age.decision == "query" and known_age.payable_amount == 15300
    undated = BILL.replace("Admitted: 2026-06-15\n", "")
    blank = SUMMARY.replace("Date of admission: 2026-06-15", "~~ ~~")
    # SENIOR shares the cost at any age. Room and nursing are paid at half.
    assert decide(undated, blank, Plan="SENIOR").payable_amount == 13600


def test_the_model_cannot_change_a_clear_digit_to_fit_a_forged_total():
    # OCR read nursing 4,000 clearly. Another row is smudged, so the model may answer.
    forged = BILL.replace("Gloves 500.00", "Gloves 50O.O0 ~\n500.00")
    forged = forged.replace("29,500", "34,500")
    bent = [LINES[0], dict(label="Nursing charges", amount=9000), *LINES[2:]]
    data = second(forged, TRANSCRIPT | dict(lines=bent, total="34,500.00"))
    assert data["issues"] or data["flags"]
