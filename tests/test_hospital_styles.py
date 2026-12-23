"""Bill habits of Indian hospitals that a sealed claim set, written without sight of this
code, showed we had missed."""

import pytest

from app.combine import combine, same_person
from app.extract import mismatch, parse
from app.vocabulary import expense
from tests.test_rules import BILL, MEMBER, SUMMARY, decide, documents

DAYWISE = """FINAL BILL (INDOOR)
NAME : EXAMPLE PERSON BILL NO : SH-64
AGE/SEX : 61/M BILL DT : 17-Jun-26
REG NO : 2713 D.O.A. : 15-Jun-26
INS.CO : STARR HEALTH D.O.D. : 17-Jun-26
DATE PARTICULARS UNITS RATE AMOUNT
15-Jun-26 ROOM RENT - PRIVATE 1 10,000.00 10,000.00
NURSING CHARGES 1 2,000.00 2,000.00
16-Jun-26 ROOM RENT - PRIVATE 1 10,000.00 10,000.00
NURSING CHARGES 1 2,000.00 2,000.00
16-Jun-26 MEDICINES 1 5,000.00 5,000.00
GROSS AMOUNT 29,000.00
LESS ADVANCE RECEIVED 20,000.00
NET PAYABLE 9,000.00"""


def test_daywise_bill_with_gross_amount_and_advance():
    # Half the room is over the limit, so 10,000 + 2,000 + 5,000, less 10% co-pay.
    result = decide(DAYWISE)
    assert (result.decision, result.payable_amount) == ("partial", 15300)
    assert result.fields.admission_date == "2026-06-15"
    assert result.fields.total_billed == 29000


def test_discount_after_the_total_needs_an_officer():
    discounted = DAYWISE.replace("LESS ADVANCE RECEIVED", "LESS DISCOUNT")
    assert decide(discounted).decision == "query"


def test_net_column_and_misread_net_amount():
    head, foot = BILL.split("Room rent")[0], "\nTotal 29,500.00 0.00 29,500.00"
    rows = """Room rent 2 10,000.00 20,000.00 0.00 «=220,000.00
Nursing charges 2 2,000.00 4,000.00 0.00 4,000.00
Pharmacy 1 5,000.00 5,000.00 0.00 5,000.00
Gloves 1 500.00 500.00 0.00 500.00"""
    result = decide(head + rows + foot)
    assert result.fraud_flags == [] and result.payable_amount == 15300


def test_two_page_bill_with_sections_and_a_misread_page_number():
    head = BILL.split("Particulars")[0]
    first = f"""{head}Page | of 2
Service Units Rate Amount
ROOM & NURSING
Single Room 2 4,000.00 8,000.00
Sub Total 8,000.00
Contd. on next page"""
    second = f"""{head}Page 2 of 2
Service Units Rate Amount
Medicines - Theatre 1 5,000.00 5,000.00
GRAND TOTAL 13,000.00
Received from patient 0.00"""
    data = combine(documents(first, second, SUMMARY), MEMBER, {})
    assert data["fields"]["total_billed"] == 13000
    assert data["issues"] == [] and data["flags"] == []


def test_two_stays_within_their_limits_need_no_officer():
    stays = """Intensive Care Unit 1 9,000.00 9,000.00
Single Room 1 4,800.00 4,800.00
Nursing Care 2 2,000.00 4,000.00
TOTAL 17,800.00"""
    head = BILL.split("Room: ")[0] + "Particulars Amount\n"
    result = decide(head + stays)
    assert result.decision == "partial" and result.payable_amount == 16020
    # One stay above its limit leaves the linked fees unclear.
    over = decide(head + stays.replace("4,800", "5,800").replace("17,800", "18,800"))
    assert over.decision == "query"


def test_two_stays_with_their_rate_in_brackets():
    stays = """ICU Charges (2 days @ Rs 9,000) 18,000.00
Ward Room Rent (4 days @ Rs 4,500) 18,000.00
Nursing Charges 4,000.00
TOTAL 40,000.00"""
    head = BILL.split("Room: ")[0] + "Particulars Amount\n"
    # Six billed days fit six nights. For the two nights of the first papers they do not.
    assert decide(head + stays).decision == "query"
    head, summary = (t.replace("2026-06-17", "2026-06-21") for t in (head, SUMMARY))
    result = decide(head + stays, summary)
    assert (result.decision, result.payable_amount) == ("partial", 36000)
    over = stays.replace("4,500) 18,000", "5,500) 22,000").replace("40,000", "44,000")
    assert decide(head + over, summary).decision == "query"


@pytest.mark.parametrize(
    "printed, same",
    [
        ("Mr. Pradip Kr. Lahiri", True),
        ("P K Lahiri", True),
        ("Pradip Sen", False),
        ("Kumar Pradhan", False),
    ],
)
def test_indian_name_abbreviations(printed, same):
    assert same_person(printed, "Pradip Kumar Lahiri") is same


def test_fragment_of_an_age_is_not_another_person():
    assert decide(BILL.replace("Age: 61", "Age: 161")).fraud_flags == []
    assert decide(BILL.replace("Age: 61", "Age: 1 Y")).fraud_flags == []


def test_excluded_care_is_never_paid():
    cosmetic = SUMMARY.replace("Pneumonia", "Cosmetic nasal deformity")
    assert decide(summary=cosmetic).decision == "reject"
    history = SUMMARY + "\nBrought to casualty with self-inflicted wound."
    assert decide(summary=history).decision == "query"
    denied = SUMMARY + "\nNo evidence of self-inflicted injury."
    assert decide(summary=denied).decision == "partial"


def test_goods_stay_goods_wherever_they_were_used():
    assert (
        expense("Pharmacy - OT Issues") == expense("Medicines - Theatre") == "covered"
    )
    assert expense("OT Charges - Major") == expense("RMO Charges") == "linked"
    assert expense("USG Abdomen") == "covered" and expense("Ambulance") == "unknown"
    assert expense("Disposable gloves") == "excluded"


def test_forged_total_still_shows():
    assert mismatch(documents(DAYWISE.replace("29,000", "39,000"))[0])


def test_hospital_name_is_not_medical_evidence():
    fever = SUMMARY.replace("DISCHARGE SUMMARY", "CITY HOSPITAL & TRAUMA CENTRE\n{}")
    fever = fever.format("DISCHARGE CARD") + "\nFor City Hospital & Trauma Centre"
    recent = dict(FirstPolicyStartDate="2026-06-01")
    assert decide(summary=fever, **recent).decision == "reject"
    hurt = fever + "\nBrought to the hospital after a road accident."
    assert decide(summary=hurt, **recent).decision == "partial"
    # The same trap for care that is never covered.
    skin = SUMMARY.replace("DISCHARGE SUMMARY", "LOTUS COSMETIC CLINIC\nDISCHARGE CARD")
    assert decide(summary=skin).decision == "partial"


def test_columns_without_punctuation():
    """Each cell is (left edge, text, right edge), the way the page reader splits a row."""
    table = [
        ["DISCHARGE SUMMARY"],
        ["Patient", "Mr. Debashis", "Mukhopadhyay", "Hospital no.", "IP29"],
        ["Age and sex", "63 years, Male", "Department", "General Medicine"],
        ["Date of Admission (DOA)", "27.10.2026"],
        ["Principal Diagnosis", "Osteoarthritis of right knee"],
        ["ICD-10", "M17.1"],
        ["Surgery / Procedure", "Total knee replacement"],
        ["Clinical Summary"],
    ]
    rows = [
        dict(
            text=" ".join(row),
            cells=[(200 * i, text, 200 * i + 90) for i, text in enumerate(row)],
            y=20 * n,
            h=10,
            confidence=96,
        )
        for n, row in enumerate(table)
    ]
    seen = {k: v["value"] for k, v in parse(rows, 0)["observations"].items()}
    assert same_person(seen["patient_name"], "Debashis Mukhopadhyay")
    assert (seen["age"], seen["admission_date"]) == ("63", "2026-10-27")
    assert seen["diagnosis"] == "Osteoarthritis of right knee"
    assert seen["procedure"] == "Total knee replacement"


@pytest.mark.parametrize(
    "printed, read",
    [
        ("Dengue fever (ICD-10: A90)", "Dengue fever"),
        ("Cataract [H25.9]", "Cataract"),
        ("Cataract (right eye)", "Cataract (right eye)"),
    ],
)
def test_diagnosis_code_is_not_part_of_the_diagnosis(printed, read):
    result = decide(summary=SUMMARY.replace("Pneumonia", printed))
    assert result.fields.diagnosis == read
