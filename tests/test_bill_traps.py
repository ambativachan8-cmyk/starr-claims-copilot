"""Honest bills that look forged, and wrong bills that look honest. An independent review
found each one by running the desk, and worked out the right answer from the policy."""

import pytest

from app.combine import combine
from app.extract import REPAIRED
from app.readings import repair_digit
from app.rules import adjudicate
from scripts.sample_policy import policy
from tests.test_rules import MEMBER, SUMMARY, documents

# At 56 there is no co-pay. SMART pays a room of ₹5,000 a day here.
PATIENT = MEMBER | dict(DateOfBirth="1970-06-15")
HEAD = """FINAL BILL
Bill No: Z9
Patient: Example Person
Age: 56
Admitted: 2026-06-15
Discharged: 2026-06-17
Particulars Amount
"""
ROOM, NURSING, PHARMACY = (
    "Room rent 2 5,000.00 10,000.00\n",
    "Nursing 4,000.00\n",
    "Pharmacy 5,000.00\n",
)
USUAL = ROOM + NURSING + PHARMACY


def settle(*bills):
    docs = documents(*bills, SUMMARY.replace("61", "56"))
    for doc in docs[:-1]:
        repair_digit(doc)
    result, trace = adjudicate(combine(docs, PATIENT, {}), PATIENT, policy("SMART"))
    return result["decision"], result["payable_amount"], result["fraud_flags"], trace["issues"]


@pytest.mark.parametrize(
    "rows, decision, payable, flags",
    [
        (USUAL + "TOTAL 19,000.00", "approve", 19000, []),
        # A discount inside the row. Undoing it would make the forged total add up.
        (
            ROOM + NURSING + "Pharmacy 1 5,000.00 5,000.00 1,000.00 4,000.00\nTOTAL 18,000.00",
            "approve",
            18000,
            [],
        ),
        (
            ROOM + NURSING + "Pharmacy 1 5,000.00 5,000.00 1,000.00 4,000.00\nTOTAL 19,000.00",
            "query",
            18000,
            ["total_mismatch"],
        ),
        # The room and its days are printed without a rate: 24,000 / 3 is 8,000 a day.
        (
            "Room rent 3 days 24,000.00\n" + NURSING + PHARMACY + "TOTAL 33,000.00",
            "partial",
            15000 + 2500 + 5000,
            [],
        ),
        # Two rooms of 8,000 and 2,000 must not become two nights of 5,000.
        (
            "Private room 8,000.00\nGeneral ward 2,000.00\n"
            + NURSING
            + PHARMACY
            + "TOTAL 19,000.00",
            "query",
            19000,
            [],
        ),
        # OCR spelled one room in two ways. Two nights of 8,000 are still one room.
        (
            "Accommodation 8,000.00\nAccommuation 8,000.00\n" + NURSING + "TOTAL 20,000.00",
            "partial",
            10000 + 2500,
            [],
        ),
        # Money given back is printed and adds up, so nobody forged anything.
        (USUAL + "Pharmacy return -500.00\nTOTAL 18,500.00", "query", 19000, []),
        (USUAL + "Less discount 500.00\nTOTAL 18,500.00", "query", 19000, []),
        (USUAL + "Less discount 500.00\nTOTAL 28,500.00", "query", 19000, ["total_mismatch"]),
        # A second, higher total needs an explanation.
        (USUAL + "Total 19,000.00\nGrand Total 91,000.00", "query", 19000, []),
        (USUAL + "Total 19,000.00\nGST 950.00\nGrand total 19,950.00", "query", 19000, []),
    ],
)
def test_bills_that_deceive(rows, decision, payable, flags):
    assert settle(HEAD + rows)[:3] == (decision, payable, flags)


LEDGER = """15-06-2026 {} 8,000 8,000
Nursing 1,000 9,000
Medicines 2,000 11,000
16-06-2026 {} {} {}
Nursing 1,000 {}
TOTAL {}.00"""


def test_a_ledger_room_is_priced_by_the_day():
    twice = LEDGER.format("Private room", "Private room", "8,000", "19,000", "20,000", "20,000")
    assert settle(HEAD + twice)[:2] == ("partial", 10000 + 2 * 625 + 2000)
    # 8,000 and 2,000 average 5,000, but the first day is above the limit.
    moved = LEDGER.format("Private room", "General ward", "2,000", "13,000", "14,000", "14,000")
    decision, _, flags, issues = settle(HEAD + moved)
    assert (decision, flags) == ("query", [])
    assert "Verify room details or multiple stays. The amount shown is before any room limit" in issues
    # One row can also hold the whole stay.
    stay = "Private room 2 days 16,000 16,000\nNursing 1,000 17,000\nMedicines 2,000 19,000\n"
    assert settle(HEAD + stay + "TOTAL 19,000.00")[:2] == ("partial", 10000 + 625 + 2000)


def test_a_ledger_may_give_money_back_and_a_misread_row_accuses_nobody():
    rows = "Semi-private room 5,000 5,000\nNursing 1,000 6,000\nMedicines 2,000 8,000\n"
    decision, payable, flags, _ = settle(HEAD + rows + "Discount 500 7,500\nTOTAL 7,500.00")
    assert (decision, payable, flags) == ("query", 8000, [])
    # 8,000 and 700 do not make 9,300, so we misread the last row.
    decision, _, flags, _ = settle(HEAD + rows + "Ambulance 700 9,300\nTOTAL 9,300.00")
    assert (decision, flags) == ("query", [])


def test_quantity_and_rate_below_a_name_must_make_the_amount_beside_them():
    rows = ROOM + NURSING + "Pharmacy\n1 x 5,000 {}\nTOTAL {}"
    assert settle(HEAD + rows.format("5,000", "19,000"))[:2] == ("approve", 19000)
    assert settle(HEAD + rows.format("9,000", "23,000"))[0] == "query"


def test_an_amount_corrected_from_its_own_row_is_confirmed():
    # OCR may have misread 7,800. A forger may also have added 1,000 to the total.
    rows = USUAL + "Injection MRP 2,800.00 1,800.00\nTOTAL 21,800.00"
    decision, _, _, issues = settle(HEAD + rows)
    assert decision == "query" and REPAIRED in issues


@pytest.mark.parametrize("label", ["Insured / Patient", "Name / Patient", "UHID 7 / Patient"])
def test_two_english_labels_with_a_slash_keep_the_whole_name(label):
    head = HEAD.replace("Patient: Example Person\nAge: 56", label + ": Example Person / Age: 56")
    assert settle(head + USUAL + "TOTAL 19,000.00")[:3] == ("approve", 19000, [])


@pytest.mark.parametrize(
    "first, second, one_bill",
    [
        ("327/IP", "327/I1P", True),  # one photo shows a stroke twice
        ("INV/1001", "INV/1101", False),
        ("INV/1001", "INV/2345", False),
    ],
)
def test_equal_invoices_with_different_numbers_are_a_question(first, second, one_bill):
    bills = [(HEAD + USUAL + "TOTAL 19,000.00").replace("Z9", n) for n in (first, second)]
    assert settle(*bills)[0] == ("approve" if one_bill else "query")
