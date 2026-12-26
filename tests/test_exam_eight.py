"""Faults that exam 8 exposed, repeated with invented papers. Exam 8 was unseen before the
frozen build sat it. Its score is in EVIDENCE.md."""

import pytest

from app import vision
from app.combine import combine, same_illness
from app.rules import adjudicate
from scripts.sample_policy import policy
from tests.test_bill_traps import HEAD, NURSING, PATIENT, PHARMACY, ROOM
from tests.test_rules import SUMMARY, documents


def bundle(*papers, summary=SUMMARY.replace("61", "56")):
    return combine(documents(*papers, summary), PATIENT, {})


def settle(*papers, **kwargs):
    result, trace = adjudicate(bundle(*papers, **kwargs), PATIENT, policy("SMART"))
    return result["decision"], result["payable_amount"], trace


INTERIM = HEAD.replace("FINAL BILL", "INTERIM BILL (patient still admitted)").replace("Z9", "INT-1")
INTERIM += "Room rent 1 5,000.00 5,000.00\nNursing 2,000.00\nPharmacy 1,000.00\nTotal 8,000.00\n"
FINAL = HEAD + ROOM + NURSING + PHARMACY + "TOTAL 19,000.00\n"
PAID = "Less: already paid against interim bill INT-1 (-) 8,000.00\nBalance collected 11,000.00\n"


@pytest.mark.parametrize("order", [(INTERIM, FINAL + PAID), (FINAL + PAID, INTERIM)])
def test_an_interim_bill_inside_the_final_bill_is_paid_once(order):
    decision, payable, _ = settle(*order)
    assert (decision, payable) == ("approve", 19000)


def test_two_bills_that_do_not_prove_the_overlap_reach_an_officer():
    # Nothing in the papers says that the second bill repeats the first.
    silent = settle(INTERIM, FINAL)
    # The final bill is smaller for the room, so it cannot contain the interim one.
    smaller = FINAL.replace(ROOM, "Room rent 1 4,000.00 4,000.00\n").replace("19,000", "13,000")
    for decision, _, trace in (silent, settle(INTERIM, smaller + PAID)):
        assert decision == "query"
        assert any("interim bill" in issue for issue in trace["issues"])


def test_an_eight_that_was_a_dotted_zero_is_removed():
    doc = documents(FINAL.replace("4,000.00", "4,000.08").replace("19,000.00", "19,000.08"))[0]
    assert [line["amount"] for line in doc["lines"]] == [10000, 4000, 5000]
    assert doc["total"]["amount"] == 19000 and doc["issues"] == []


def test_real_paise_are_kept():
    text = FINAL.replace("4,000.00", "4,000.08").replace("5,000.00\nTOTAL", "5,000.50\nTOTAL")
    doc = documents(text.replace("19,000.00", "19,000.58"))[0]
    assert [line["amount"] for line in doc["lines"]] == [10000, 4000.08, 5000.5]


def test_a_day_wise_bill_over_two_pages():
    heading = "Bill No: Z9\nPatient: Example Person\n"
    first = HEAD.replace("FINAL BILL", "Day-wise Statement of Charges")
    first += "Day 1 - Monday, 15-Jun-2026\nRoom rent 5,000.00\nNursing 2,000.00\n"
    first += "Total for day 1 7,000.00\nCarried to next page 7,000.00\nPage 1 of 2\n"
    second = heading + "Particulars Amount\nBrought forward from page 1 7,000.00\n"
    second += "Day 2 - Tuesday, 16-Jun-2026\nRoom rent 5,000.00\nNursing 2,000.00\n"
    second += "Pharmacy 5,000.00\nTotal for day 2 12,000.00\nNet bill amount 19,000.00\nPage 2 of 2"
    merged = bundle(first, second)
    assert [line["amount"] for line in merged["lines"]] == [5000, 2000, 5000, 2000, 5000]
    assert merged["issues"] == [] and merged["flags"] == []


def test_a_day_no_calendar_has_is_flagged_when_it_is_printed_twice():
    summary = SUMMARY.replace("61", "56").replace("2026-06-17", "31 Jun 2026")
    twice = bundle(FINAL.replace("2026-06-17", "31 Jun 2026"), summary=summary)
    assert twice["flags"] == ["impossible_dates"]
    assert twice["fields"]["discharge_date"] == "2026-06-17"  # two room days are billed
    # One such print may be our own misreading.
    assert bundle(FINAL, summary=summary)["flags"] == []


@pytest.mark.parametrize(
    "procedure, asked", [("Medical management", False), ("Phaco with IOL", True)]
)
def test_only_a_procedure_that_can_change_the_answer_needs_confirming(procedure, asked):
    docs = documents(FINAL, SUMMARY.replace("61", "56"))
    docs[1]["observations"]["procedure"] = dict(value=procedure, page=1, row=0, alone=True)
    issues = combine(docs, PATIENT, {})["issues"]
    assert any("The procedure on page 2" in issue for issue in issues) == asked


@pytest.mark.parametrize("day, conflict", [("2026-06-16", False), ("2026-06-19", True)])
def test_the_date_of_a_supplier_invoice_is_not_another_stay(day, conflict):
    invoice = HEAD.replace("FINAL BILL", "TAX INVOICE").replace("Z9", "GOS/1190")
    invoice = invoice.replace("2026-06-15", day).replace("2026-06-17", day)
    issues = bundle(FINAL, invoice + "Implant 9,000.00\nTOTAL 9,000.00")["issues"]
    assert any(issue.startswith("Conflicting") for issue in issues) == conflict


def second_look(text, answer):
    doc = documents(text)[0]
    vision.merge(doc, answer)
    return doc


def entry(label, amount, quantity=None, rate=None):
    return dict(label=label, amount=amount, quantity=quantity, rate=rate)


ROWS = [entry("Room rent", 10000), entry("Nursing", 4000), entry("Pharmacy", 5000)]


def test_a_room_discounted_in_its_own_row_keeps_its_daily_rate():
    text = HEAD + "Room rent 2 12,000.00 10% 1,200.00 10,800.00\nNursing 4,000.00\n~~ S,000\n"
    text += "Rate after concession 5,400.00 a day\nTOTAL 19,800.00\n"
    rows = [entry("Room rent", 10800, 2, 12000), *ROWS[1:]]
    doc = second_look(text, dict(kind="bill", lines=rows, total=19800))
    assert (doc["room"]["rate"], doc["room"]["days"]) == (5400, 2)


@pytest.mark.parametrize(
    "first, second, same",
    [
        ("Fibroid uterus", "Multiple fibroids of uterus with heavy bleeding", True),
        ("Fracture of clavicle", "Displaced fracture of middle third of left clavicle", True),
        ("Fracture of left femur", "Fracture of right femur", False),
        ("Fibroid", "Heavy bleeding, no fibroid", False),
        ("Dengue fever", "Viral fever", False),
        ("Hypothyroidism", "Primary hyperthyroidism", False),
    ],
)
def test_the_same_illness_in_fewer_words_is_no_conflict(first, second, same):
    assert same_illness(first, second) == same_illness(second, first) == same
