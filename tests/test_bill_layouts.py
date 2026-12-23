"""Bill layouts from the sixth unseen exam. Each test is one cause, in invented words."""

import pytest

from app import vision
from app.extract import combine, parse, settled
from app.vocabulary import expense
from tests.test_rules import BILL, MEMBER, SUMMARY, documents

PAGE_ONE = """Example Hospital
FINAL BILL Bill No: Z9 Page 1 of 2
Patient: Example Person
Particulars Amount
Room rent 10,000.00
Nursing charges 4,000.00
Carried forward 14,000.00"""
PAGE_TWO = """Example Hospital
FINAL BILL Bill No: Z9 Page 2 of 2
Patient: Example Person
Brought forward 14,000.00
Pharmacy 5,000.00
TOTAL 19,000.00"""


def read(text):
    lines = enumerate(text.splitlines())
    rows = [dict(text=line, y=i * 30, h=20, cells=[]) for i, line in lines]
    return parse(rows, 0)


def test_a_page_that_misses_its_own_subtotal_is_read_again():
    assert settled(read(PAGE_ONE))
    assert not settled(read(PAGE_ONE.replace("Nursing charges 4,000.00\n", "")))


def test_a_row_we_lost_before_the_carried_total_accuses_nobody():
    whole = combine(documents(PAGE_ONE, PAGE_TWO, SUMMARY), MEMBER, {})
    assert whole["fields"]["total_billed"] == 19000 and whole["flags"] == []
    lost = PAGE_ONE.replace("Nursing charges 4,000.00\n", "")
    found = combine(documents(lost, PAGE_TWO, SUMMARY), MEMBER, {})
    assert found["flags"] == [] and found["issues"]
    forged = PAGE_TWO.replace("19,000", "91,000")
    accused = combine(documents(PAGE_ONE, forged, SUMMARY), MEMBER, {})
    assert accused["flags"] == ["total_mismatch"]


def test_two_invoices_may_share_a_total_but_a_second_photo_is_paid_once():
    other = """Example Hospital
FINAL BILL Bill No: K4471
Patient: Example Person
Particulars Amount
Room rent 12,000.00
Nursing charges 3,000.00
Pharmacy 9,000.00
Gloves 5,500.00
TOTAL 29,500.00"""
    both = combine(documents(BILL, other, SUMMARY), MEMBER, {})
    assert both["fields"]["total_billed"] == 59000
    again = combine(documents(BILL, BILL, SUMMARY), MEMBER, {})
    assert again["fields"]["total_billed"] == 29500


def test_a_tax_summary_is_not_charged_again():
    taxed = PAGE_ONE.replace(" Page 1 of 2", "").replace(
        "Carried forward 14,000.00",
        "Pharmacy 5,000.00\nTaxable + exempt value 18,500.00\nGST 500.00\nTOTAL 19,000.00",
    )
    assert sum(line["amount"] for line in read(taxed)["lines"]) == 19000
    # GST that is charged on top of the rows is part of the bill.
    on_top = taxed.replace("TOTAL 19,000", "TOTAL 19,500")
    assert sum(line["amount"] for line in read(on_top)["lines"]) == 19500


def test_the_amount_may_come_first():
    slip = """Example Pharmacy
CREDIT INVOICE Invoice No. P-77
Patient: Example Person
Amount Item Qty MRP
944.00 Inj. Ceftriaxone 1g 8 118.00
2,550.00 Inj. Methylprednisolone 2 1,275.00
520.00 Tab. Pantoprazole
4,014.00 TOTAL (inclusive of GST)"""
    doc = read(slip)
    assert [line["amount"] for line in doc["lines"]] == [944, 2550, 520]
    assert doc["total"]["amount"] == 4014


@pytest.mark.parametrize("field, value", [("dob", "1950-01-01"), ("age", "3")])
def test_a_model_alone_never_accuses_the_patient(field, value):
    docs = documents(BILL, SUMMARY)
    docs[1]["observations"].pop(field, None)
    docs[1]["rows"] = [r for r in docs[1]["rows"] if "Age" not in r["text"]]
    vision.merge(docs[1], {"kind": "discharge", field: value})
    assert combine(docs, MEMBER, {})["flags"] == []


def test_a_date_only_the_model_read_is_a_question_not_a_fraud():
    docs = documents(BILL)
    slip = dict(kind="discharge", page=1, rows=[], observations={}, lines=[], issues=[])
    vision.merge(slip, dict(admission_date="2026-09-01", discharge_date="2025-09-08"))
    data = combine([*docs, slip], MEMBER, {})
    assert "impossible_dates" not in data["flags"]


@pytest.mark.parametrize(
    "label, kind",
    [
        ("Femoral component, cemented", "covered"),
        ("Interlocking nail set", "covered"),
        ("CBC, LFT, RFT", "covered"),
        ("Attender charges", "excluded"),
        ("18/Oct/2026 AMOUNT BILLED", "unknown"),
    ],
)
def test_expense_names(label, kind):
    assert expense(label) == kind


def test_only_pages_ocr_can_hardly_read_get_the_handwriting_guide(monkeypatch):
    asked = []
    monkeypatch.setattr(
        vision, "look", lambda jpeg, by_hand: asked.append((jpeg, by_hand))
    )
    docs = documents(BILL, "a b\nc d")
    for row in docs[0]["rows"]:
        row["confidence"] = 95
    vision.read_again(docs, [b"print", b"pen"])
    assert sorted(asked) == [(b"pen", True), (b"print", False)]
