"""Bill layouts from the sixth unseen exam. Each test is one cause, in invented words."""

import cv2
import numpy as np
import pytest

from app import extract, pages, readings, vision
from app.combine import combine
from app.extract import parse
from app.readings import settled
from app.vocabulary import expense, listed_treatments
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


LEDGER = """Example Hospital
IN-PATIENT LEDGER BILL Bill No: L7
Patient: Example Person
Date Service rendered Debit (Rs) Running bal.
21-Oct-2026 Twin-sharing ward bed 5,000 5,000
Nursing care 1,200 6,200
Medicines issued 2,300 8,500
Day total 21-Oct-2026 8,500
22-Oct-2026 Twin-sharing ward bed 5,000 13,500
Nursing care 1,200 14,700
Day total 22-Oct-2026 6,200
GRAND TOTAL 14,700.00"""


def test_a_ledger_charges_the_debit_and_never_the_running_balance():
    doc = read(LEDGER)
    assert [line["amount"] for line in doc["lines"]] == [5000, 1200, 2300, 5000, 1200]
    assert settled(doc) and doc["lines"][0]["rate"] == 5000
    # The balances prove the rows, so a total that differs from them is the forged number.
    forged = read(LEDGER.replace("14,700.00", "41,700.00"))
    found = combine(documents(LEDGER.replace("14,700.00", "41,700.00"), SUMMARY), MEMBER, {})
    assert len(forged["lines"]) == 5 and found["flags"] == ["total_mismatch"]
    # Without one charge the balances no longer follow, and nothing is proven.
    assert not settled(read(LEDGER.replace("Medicines issued 2,300 8,500\n", "")))


SMALL_RATES = """Example Hospital
Statement of charges
Invoice KTC-26-0044, issued 29 Nov 2026
Patient: Example Person
Private room
4 x 5,000 20,000
Nursing care 4,800
4 x 1,200
Medicines
1 x 16,240 le,2ao
Total 41,040"""


def test_rates_in_small_type_below_each_expense():
    doc = read(SMALL_RATES)
    assert [(line["label"], line["amount"]) for line in doc["lines"]] == [
        ("Private room", 20000),
        ("Nursing care", 4800),
        ("Medicines", 16240),
    ]
    assert doc["room"]["rate"] == 5000 and doc["room"]["days"] == 4 and settled(doc)
    # A name that lost its amount is our own bad reading, so it accuses nobody.
    lost = SMALL_RATES.replace("1 x 16,240 le,2ao\n", "")
    found = combine(documents(lost, SUMMARY), MEMBER, {})
    assert found["flags"] == [] and found["issues"]


def test_the_reading_that_adds_up_beats_the_one_with_more_rows(monkeypatch):
    good = "TAX INVOICE\nInvoice No: G1\nDescription Amount\nNursing 800.00\n"
    good += "Medicines 2,310.00\nBiometry 1,900.00\nInvoice total 5,010.00"
    bad = good.replace("2,310.00", "310.00").replace("Invoice total", "GST 110.00\nInvoice total")
    seen = iter([bad, good] + [bad] * 6)

    def page(image, erase=True):
        lines = enumerate(next(seen).splitlines())
        return [dict(text=t, y=i * 30, h=20, cells=[]) for i, t in lines], b""

    monkeypatch.setattr(pages, "read_page", page)
    doc, _ = readings.read_document(np.full((40, 40), 255, np.uint8), 0)
    assert [line["amount"] for line in doc["lines"]] == [800, 2310, 1900]


def test_a_doctors_short_form_is_a_diagnosis_only_on_a_discharge_page():
    note = "Example Hospital\n{}\nDx Dengue fever\nRx done: IV fluids"
    found = read(note.format("Discharge note"))["observations"]
    assert found["diagnosis"]["value"] == "Dengue fever"
    assert found["procedure"]["value"] == "IV fluids"
    scan = "Example Laboratory\nImpression: Normal study"
    assert "diagnosis" not in read(scan)["observations"]


@pytest.mark.parametrize(
    "label, kind",
    [
        ("Pre-operative blood tests", "covered"),
        ("Post operative X-ray", "covered"),
        ("Operative charges", "linked"),
        ("Pre-operative visit", "linked"),
        ("Shaver blade, irrigation set", "covered"),
    ],
)
def test_a_test_before_the_operation_is_still_a_test(label, kind):
    assert expense(label) == kind


def test_an_operation_that_only_treats_an_inguinal_hernia_is_on_the_waiting_list():
    terms = dict(listed=["inguinal hernia"])
    assert listed_treatments("Lichtenstein tension-free hernioplasty", terms)
    assert not listed_treatments("Umbilical hernioplasty", terms)


def printed(paper, ink):
    page = np.full((1600, 1200), 250, np.uint8)
    page[:, 900:] = paper
    for row in range(8):
        place = (930, 200 + row * 90)
        cv2.putText(page, "Asha Example", place, cv2.FONT_HERSHEY_SIMPLEX, 1.1, ink, 3)
    return page


def test_white_print_on_a_dark_side_panel_becomes_dark_on_light():
    flipped = pages.flip_dark_panels(printed(paper=50, ink=255))
    assert np.median(flipped[:, 940:]) == 205 and flipped[:, 940:1180].min() == 0
    # Dark letters in a shadow stay dark letters.
    shadow = printed(paper=90, ink=10)
    assert np.array_equal(pages.flip_dark_panels(shadow), shadow)


def test_a_total_named_in_two_languages():
    bill = "FINAL BILL Bill No: H2\nPatient: Example Person\nTTRT / Amount Particulars\n"
    bill += "9,000/- 3ante / Private room 2 x 4,500\n900/- aay / Medicines\n9,900/- Het aT / TOTAL"
    doc = read(bill)
    assert doc["total"]["amount"] == 9900
    assert [line["amount"] for line in doc["lines"]] == [9000, 900]


def test_a_label_in_two_languages_keeps_the_hindi_half_out_of_the_value():
    row = "Wl / Patient: Kishor Bhalerao SY / Age: 44 fet / Sex: M"
    found = read("Example Hospital\nFINAL BILL\n" + row)["observations"]
    assert found["patient_name"]["value"] == "Kishor Bhalerao" and found["age"]["value"] == "44"
    # Here the slash only separates two facts, so nothing is dropped.
    found = read("FINAL BILL\nPatient: Kishor Bhalerao / Age: 44 / Sex: M")["observations"]
    assert found["patient_name"]["value"] == "Kishor Bhalerao" and found["age"]["value"] == "44"


@pytest.mark.parametrize("sure, flags", [(94, ["name_age_mismatch"]), (60, [])])
def test_a_clear_name_counts_even_when_the_rest_of_its_row_is_smudged(sure, flags):
    docs = documents("FINAL BILL Bill No: H3\nPatient: Kishor Bhalerao\nTotal 900.00", SUMMARY)
    row = docs[0]["rows"][1]
    row["confidence"] = 57
    row["sure"] = [("Wl", 9), ("Patient:", 90), ("Kishor", sure), ("Bhalerao", 95)]
    assert combine(docs, MEMBER, {})["flags"] == flags


@pytest.mark.parametrize("times", ["4 x 7,500", "4x7,500", "4x 7,500", "4 x.7,500", "4 7,500"])
def test_a_room_rate_printed_as_days_times_rent(times):
    doc = read(f"FINAL BILL\nDescription Amount\nSingle A/C room {times} 30,000\nTotal 30,000")
    assert doc["room"]["rate"] == 7500 and doc["room"]["days"] == 4
    assert doc["lines"][0]["label"] == "Single A/C room"


def test_a_title_is_not_half_of_a_clear_name():
    docs = documents("FINAL BILL Bill No: H4\nPatient: Mrs. Example Gs\nTotal 900.00", SUMMARY)
    row = docs[0]["rows"][1]
    row["confidence"] = 57
    row["sure"] = [("Patient:", 90), ("Mrs.", 93), ("Example", 95), ("Gs", 0)]
    assert combine(docs, MEMBER, {})["flags"] == []


def test_a_table_heading_beside_a_side_panel_is_not_the_patient():
    found = read("LEDGER BILL Bill No: L9\nPatient Name Service rendered Debit (Rs) Running bal.")
    assert "patient_name" not in found["observations"]


def test_a_misread_digit_is_repaired_from_the_same_row_and_a_forged_total_is_not():
    bill = """TAX INVOICE
Invoice No: G7
Description Qty Gross Disc GST Net
Nursing 3 2,700.00 - Nil - 2,700.00
Medicines 1 4,100.00 - 5% 205.00 4,305.00
Platelet concentrate 1 7,925.00 - Nil - 1,925.00
GST 205.00
Invoice total 14,930.00"""
    doc = read(bill)
    readings.repair_digit(doc)
    assert [line["amount"] for line in doc["lines"]] == [2700, 4305, 7925]
    # No figure on any row explains 19,930. For 14,725 the medicines before tax would, but
    # 4,100 is not a misread 4,305. Both differences stay visible.
    for total in ("19,930", "14,725"):
        forged = read(bill.replace("1,925.00", "7,925.00").replace("14,930", total))
        before = [line["amount"] for line in forged["lines"]]
        readings.repair_digit(forged)
        assert [line["amount"] for line in forged["lines"]] == before and extract.mismatch(forged)
