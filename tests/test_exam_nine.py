"""Faults that exam 9 exposed on the live build, repeated with invented papers. Its blind
score is in EVIDENCE.md."""

import pytest

from app import vision
from app.combine import combine
from app.extract import classify
from tests.test_bill_traps import HEAD, NURSING, PATIENT, PHARMACY, ROOM
from tests.test_exam_eight import settle
from tests.test_rules import SUMMARY, documents

WARD = HEAD + ROOM + NURSING + PHARMACY + "TOTAL 19,000.00\n"
MEMO = (
    "EXAMPLE MEDICAL STORE CASH MEMO\nMemo no. EMS-20877\n"
    "Patient: Example Person Doctor: Dr. Example\nItem Batch Exp. Qty MRP Amount\n"
    "1 Inj Ceftriaxone medicines 82190 08/27 12 128.00 1,536.00\n"
    "2 Tab Azithromycin medicines 82273 08/27 5 24.00 12000\n"
    "3 Toiletries 82771 03/27 1 140.00 140.00\n"
    "Net amount (incl. of all taxes) 1,796.00\n"
)
GROSS_AND_NET = (
    HEAD.replace("Particulars Amount", "Charge Gross Hospital discount Net")
    + "Room rent 4,500.00 0.00 4,500.00\nSurgeon fees 32,000.00 3,200.00 28,800.00\n"
    "OT charges 14,000.00 1,400.00 12,600.00\nPharmacy 4,680.00 0.00 4,680.00\n"
    "Total 55,180.00 4,600.00 50,580.00\n"
)


def columns(doc):
    """The same rows with a position for every word, as OCR gives them."""
    for index, row in enumerate(doc["rows"]):
        words = row["text"].split()
        money = [w for w in words if w[0].isdigit() and "." in w]
        name = " ".join(w for w in words if w not in money)
        cells = [(10, name, 200)] + [(300 * i, w, 300 * i + 90) for i, w in enumerate(money, 1)]
        row.update(cells=cells, y=30 * index, h=20)
    return doc


def test_a_pharmacy_cash_memo_is_paid_with_the_ward_bill():
    # It names tablets and a doctor like a prescription, and its money vanished without a word.
    decision, payable, trace = settle(WARD, MEMO)
    assert (decision, payable) == ("approve", 19000 + 1536 + 120)
    assert trace["issues"] == []


@pytest.mark.parametrize("amounts", [[5000], [2000, 3000]])
def test_a_memo_equal_to_a_line_of_the_ward_bill_may_be_the_same_money(amounts):
    # The ward bill already says "Pharmacy 5,000". Both were paid, without a question.
    memos = [
        f"EXAMPLE MEDICAL STORE CASH MEMO\nMemo no. EMS-{amount}\n"
        f"Patient: Example Person\nInj Ceftriaxone medicines {amount:,}.00\nTOTAL {amount:,}.00\n"
        for amount in amounts
    ]
    decision, _, trace = settle(WARD, *memos)
    assert decision == "query"
    assert [i for i in trace["issues"] if "includes the other bill" in i]


def test_the_last_column_is_the_bill_after_a_discount():
    from app.extract import parse

    doc = columns(documents(GROSS_AND_NET)[0])
    again = parse(doc["rows"], 0)
    assert again["total"]["amount"] == 50580
    assert sum(line["amount"] for line in again["lines"]) == 50580


@pytest.mark.parametrize(
    "text, kind",
    [
        ("Rx\nTab A 1,200.00\nTab B 340.00\nInj C 560.00\nAmount 2,100.00", "bill"),
        ("Rx\nTab Paracetamol 650 mg\nTab Pantoprazole 40 mg", "prescription"),
        ("Laboratory\nTotal cholesterol 186 100.00 - 200.00\n" * 6, "other"),
        ("Estimated expenses\nRoom 5,000.00\nSurgeon 9,000.00\nOT 7,000.00\n" * 2, "other"),
        ("Bill No. Z9\nDISCHARGE SUMMARY\nFever for three days", "discharge"),
        ("HOSPITAL BILL\nBill No. Z9\nDiagnosis: Hernia\nItem Units Claimed\nRoom 2 6000", "bill"),
        ("Bill No. Z9\nDischarge summary enclosed\nParticulars Amount\nRoom 5", "bill"),
    ],
)
def test_money_decides_what_an_unclear_page_is(text, kind):
    assert classify(text.replace("\n", " \n ")) == kind


@pytest.mark.parametrize("last", ["TOTAL 19,000.00\n", ""])
def test_a_summary_page_and_its_items_are_counted_once(last):
    summary = HEAD + "Room and nursing 14,000.00\nMedicines 5,000.00\nTOTAL 19,000.00\n"
    items = "Particulars Amount\n" + ROOM + NURSING + PHARMACY + last
    docs = documents(summary, items, SUMMARY)
    for doc, file in zip(docs, (1, 1, 2)):
        doc["file"] = file
    bundle = combine(docs, PATIENT, {})
    assert sum(line["amount"] for line in bundle["lines"]) == 19000
    assert not {"Verify bill number", "Incomplete invoice"} & set(bundle["issues"])
    # A second reading that slips on a proven page changes nothing.
    vision.merge(docs[1], dict(lines=[dict(label="Room rent", amount=1)], total=1))
    assert sum(line["amount"] for line in docs[1]["lines"]) == 19000


@pytest.mark.parametrize(
    "ages, sure, flags, asked",
    [
        (("61", "64"), 80, [], True),  # one shaky pen stroke, and another page is right
        (("61", "64"), 95, ["name_age_mismatch"], False),  # clearly printed
        (("64", "64"), 80, ["name_age_mismatch"], False),  # nothing supports the real age
        (("61", "69"), 80, ["name_age_mismatch"], False),  # 1 and 9 do not look alike
    ],
)
def test_a_shaky_digit_in_an_age_is_a_question(ages, sure, flags, asked):
    ward = WARD.replace("Age: 56", f"Age: {ages[0]}")
    docs = documents(ward, SUMMARY.replace("61", ages[1]))
    row = docs[1]["observations"]["age"]["row"]
    docs[1]["rows"][row]["confidence"] = sure
    member = PATIENT | dict(DateOfBirth="1965-01-01")
    bundle = combine(docs, member, {})
    assert bundle["flags"] == flags
    assert ("Confirm the age on the page" in bundle["issues"]) == asked


def test_a_diagnosis_may_run_on_into_the_next_row():
    text = "DISCHARGE SUMMARY\nPatient wants a new nose shape. No injury. No\nbreathing difficulty."
    doc = documents(text)[0]
    vision.merge(doc, dict(diagnosis="New nose shape. No injury. No breathing difficulty."))
    assert not doc["observations"]["diagnosis"].get("unseen")


def test_a_garbled_department_total_is_no_charge():
    rows = ROOM + NURSING + "Cepar inven total 14,000.00\n" + PHARMACY + "Ceper ure total 5,000.00\n"
    doc = documents(HEAD + rows + "TOTAL 19,000.00\n")[0]
    assert [line["amount"] for line in doc["lines"]] == [10000, 4000, 5000]
    assert doc["total"]["amount"] == 19000 and doc["issues"] == []
    # One that covers every row is the total itself, with a damaged first word.
    mixed = documents(HEAD + ROOM + "Departinent total 10,000.00\n" + NURSING + "Department total 4,000.00\n")
    assert "total" not in mixed[0]
    alone = documents(HEAD + ROOM + NURSING + "Crard total 14,000.00\n")[0]
    assert alone["total"]["amount"] == 14000
