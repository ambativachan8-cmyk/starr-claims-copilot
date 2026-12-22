from copy import deepcopy
from app.extract import parse, combine
from app.rules import adjudicate, wording
from app.schemas import ClaimResult

MEMBER = {
    "Plan": "SMART",
    "DateOfBirth": "1965-06-15",
    "MemberName": "Example Person",
    "PolicyNumber": "S-123",
    "FirstPolicyStartDate": "2024-06-15",
    "SumInsured": "500000",
}

BILL = """FINAL BILL
Bill No: Z9
Patient: Example Person
Age: 61
Admitted: 2026-06-15
Discharged: 2026-06-17
Room: Single @ Rs 10,000/day x 2
Particulars Amount
Room rent 20,000.00
Nursing charges 4,000.00
Pharmacy 5,000.00
Gloves 500.00
TOTAL 29,500.00"""
SUMMARY = """DISCHARGE SUMMARY
Name: Example Person
Age: 61
Diagnosis: Pneumonia
Date of admission: 2026-06-15
Date of discharge: 2026-06-17"""


def documents(*texts):
    return [
        parse(
            [dict(text=line, y=1, h=5, confidence=98) for line in text.splitlines()], i
        )
        for i, text in enumerate(texts)
    ]


def decide(bill=BILL, summary=SUMMARY, prior=(), **changes):
    member = dict(MEMBER, **changes)
    data = combine(documents(bill, summary), member, prior)
    policy = dict(
        plan=member["Plan"],
        clauses={f"{a}.{b}": {} for a in range(1, 8) for b in range(1, 5)},
    )
    result, trace = adjudicate(data, member, policy)
    assert sum(l["payable"] for l in trace["lines"]) == result["payable_amount"]
    return ClaimResult(**result)


def test_threshold_and_unchanged_pharmacy():
    assert decide().payable_amount == 15300
    assert decide(DateOfBirth="1965-06-16").payable_amount == 17000
    assert decide(bill=BILL.replace("Single", "ICU")).payable_amount == 26100


def test_calendar_boundaries_and_caps():
    cataract = SUMMARY.replace("Pneumonia", "Cataract")
    bill = BILL.replace("5,000.00", "55,000.00").replace("29,500", "79,500")
    assert decide(bill, cataract).payable_amount == 36000
    assert decide(bill, cataract, Plan="SENIOR").payable_amount == 24000
    assert decide(bill, cataract, Plan="FAMILY").payable_amount == 35000
    assert (
        decide(bill, cataract, FirstPolicyStartDate="2024-06-16").decision == "reject"
    )
    assert decide(FirstPolicyStartDate="2026-05-16").decision == "partial"
    assert decide(FirstPolicyStartDate="2026-05-17").decision == "reject"
    assert (
        decide(
            summary=SUMMARY.replace("Pneumonia", "Accident"),
            FirstPolicyStartDate="2026-06-01",
        ).decision
        == "partial"
    )


def test_all_signals_and_copy():
    data = combine(documents(BILL, BILL, SUMMARY), MEMBER, {})
    assert len(data["lines"]) == 4 and data["flags"] == []
    result = decide(
        BILL.replace("29,500", "45,500").replace("06-17", "06-14"),
        SUMMARY.replace("Age: 61", "Age: 51"),
        {"z9": "EARLIER"},
    )
    assert set(result.fraud_flags) == {
        "impossible_dates",
        "name_age_mismatch",
        "total_mismatch",
        "duplicate_bill",
    }
    assert result.decision == "query" and result.payable_amount == 15300


def test_missing_member_and_unknown_item():
    data = combine(documents(BILL, SUMMARY), None, set())
    result, trace = adjudicate(deepcopy(data), None, None)
    assert result["decision"] == "query" and result["payable_amount"] == 0
    assert decide(BILL.replace("Pharmacy", "Other service")).decision == "query"


def test_full_payment():
    bill = BILL.replace("Single", "ICU").replace("Gloves", "Diagnostics")
    assert decide(bill, Plan="FAMILY").decision == "approve"


def test_citations_are_whole_sentences(tmp_path):
    import pymupdf

    text = "2. Coverage\n2.1 Treatment is paid, subject to Section\n4.\n3. Waiting periods\n3.1 Thirty days.\n4. Limits\n4.1 One percent."
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((50, 60), text)
        pdf.save(tmp_path / "smart_policy_wording.pdf")
    clauses = wording(str(tmp_path), "SMART")["clauses"]
    assert clauses["2.1"]["text"] == "Treatment is paid, subject to Section 4."
    assert clauses["3.1"]["text"] == "Thirty days."


def test_excluded_care_in_other_words_reaches_an_officer_without_a_model():
    for words in ("Abdominoplasty", "Rat poison ingestion", "Hair transplant"):
        assert decide(summary=SUMMARY.replace("Pneumonia", words)).decision == "query"
    for words in ("Acute food poisoning", "Viral fever, no poisoning"):
        found = decide(summary=SUMMARY.replace("Pneumonia", words))
        assert (found.decision, found.payable_amount) == ("partial", 15300)
