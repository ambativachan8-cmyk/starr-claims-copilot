"""The smallest change on a page that must change what the reader believes."""

import pytest

from app.extract import (
    CONTRADICTED,
    amount_last,
    balancing,
    combine,
    mismatch,
    number,
    parse,
    parse_date,
    repair_digit,
    same_rows,
    story,
    vote,
)
from tests.test_rules import BILL, MEMBER, SUMMARY, documents

UNREADABLE = "Unreadable bill row"


def claim(*pages, **changes):
    return combine(documents(*(pages or (BILL, SUMMARY))), MEMBER | changes, {})


@pytest.mark.parametrize(
    "printed, read",
    [
        ("15-06-26", "2026-06-15"),
        ("15-06-65", "1965-06-15"),  # no claim lies in the future
        ("15 June 2026", "2026-06-15"),
        ("2026-06-15", "2026-06-15"),
    ],
)
def test_dates(printed, read):
    assert parse_date(printed) == read


@pytest.mark.parametrize(
    "printed, read", [("1,200,00", 1200), ("1,20,000", 120000), ("1,200.50", 1200.5)]
)
def test_a_decimal_point_read_as_a_comma(printed, read):
    assert number(printed) == number(str(read))


@pytest.mark.parametrize(
    "total, flags", [("29,500.99", []), ("29,501.00", ["total_mismatch"])]
)
def test_a_total_is_forged_from_one_rupee(total, flags):
    assert claim(BILL.replace("29,500.00", total), SUMMARY)["flags"] == flags


@pytest.mark.parametrize("age, flags", [(62, []), (63, ["name_age_mismatch"])])
def test_one_year_of_slack_in_a_printed_age(age, flags):
    # The insured turns 61 on the day of admission.
    assert claim(BILL.replace("Age: 61", f"Age: {age}"), SUMMARY)["flags"] == flags


@pytest.mark.parametrize(
    "born, flags",
    [
        ("15-06-1965", []),
        ("16-06-1965", ["name_age_mismatch"]),
        ("15-06-2026", []),  # the admission date read under the wrong label
    ],
)
def test_a_printed_birth_date_must_match_the_core(born, flags):
    summary = SUMMARY.replace("Age: 61", f"Age: 61\nDate of birth: {born}")
    assert claim(BILL, summary)["flags"] == flags


@pytest.mark.parametrize(
    "start, flags", [("2026-06-15", []), ("2026-06-16", ["impossible_dates"])]
)
def test_an_admission_before_the_policy_began(start, flags):
    assert claim(FirstPolicyStartDate=start)["flags"] == flags


def test_another_policy_number_is_a_question():
    other = SUMMARY.replace("Age: 61", "Age: 61\nPolicy No: S-124")
    assert "Check printed policy number" in claim(BILL, other)["issues"]
    same = SUMMARY.replace("Age: 61", "Age: 61\nPolicy No: S-123")
    assert "Check printed policy number" not in claim(BILL, same)["issues"]


def test_two_pages_that_disagree_are_a_question():
    second = SUMMARY.replace("Date of discharge: 2026-06-17", "Date of discharge: 2026-06-18")
    assert "Conflicting discharge_date" in claim(BILL, SUMMARY, second)["issues"]
    day_care = SUMMARY.replace("2026-06-17", "2026-06-15")
    day_bill = BILL.replace("Discharged: 2026-06-17", "Discharged: 2026-06-15")
    assert "Verify day care eligibility under 1.1" in claim(day_bill, day_care)["issues"]


def test_one_invoice_with_two_totals_is_a_question_and_is_counted_once():
    second = BILL.replace("5,000.00", "6,000.00").replace("29,500", "30,500")
    data = claim(BILL, second, SUMMARY)
    assert "Conflicting versions of one invoice" in data["issues"]
    assert data["fields"]["total_billed"] == 29500


@pytest.mark.parametrize(
    "theirs, same",
    [([1, 2, 8, 9], True), ([1, 7, 8, 9], False), ([1, 2, 3], False)],
)
def test_a_second_photo_shares_at_least_half_of_its_amounts(theirs, same):
    ours, theirs = (
        dict(lines=[dict(amount=value) for value in values])
        for values in ([1, 2, 3, 4], theirs)
    )
    assert same_rows(ours, theirs) == same


FIRST = """FINAL BILL
Bill No: Z9
Patient: Example Person
Page 1 of 2
Particulars Amount
Room rent 20,000.00
Nursing charges 4,000.00
Carried forward 24,000.00"""
SECOND = """FINAL BILL
Bill No: Z9
Patient: Example Person
Page 2 of 2
Particulars Amount
Brought forward 24,000.00
Pharmacy 5,000.00
Gloves 500.00
TOTAL 29,500.00"""


def test_an_amount_carried_to_the_next_page_is_counted_once():
    data = claim(FIRST, SECOND, SUMMARY)
    assert data["fields"]["total_billed"] == 29500 and data["flags"] == []
    assert "Incomplete invoice" not in data["issues"]
    # The second page alone proves its own rows and still misses the first page.
    page = documents(SECOND)[0]
    assert page["issues"] == [] and page["brought"] == 24000


@pytest.mark.parametrize("discount, billed", [("0.00", 5000), ("500.00", 4500)])
def test_a_discount_column_is_taken_off_its_own_row(discount, billed):
    row = f"Pharmacy 1 5,000.00 5,000.00 {discount} {billed:,}.00"
    bill = BILL.replace("Pharmacy 5,000.00", row).replace("29,500", f"{24500 + billed:,}")
    data = claim(bill, SUMMARY)
    assert data["fields"]["total_billed"] == 24500 + billed and data["flags"] == []


def test_readings_that_disagree_about_the_total_prove_nothing():
    assert balancing([[10, 20, 30], [10, 25, 30]]) == (10, 20)
    assert balancing([[10, 20, 30], [10, 25, 35]]) is None
    assert balancing([[10, 20, None]]) is None
    # 10 + 25 and 15 + 20 both make 35, so nobody can say which was printed.
    assert balancing([[10, 20, 35], [15, 25, 35]]) is None


def test_most_readings_decide_the_rupees_and_differing_paise_are_speckle():
    doc = documents(BILL.replace("4,000.00", "4,000.50").replace("29,500", "30,000"))[0]
    assert "Fractional line requires paise review" in doc["issues"]
    rows = [20000.0, 4000.5, 5000.0, 500.0, 30000.0]
    others = [[20000.0, 4000.2, 5000.0, 500.0, 30000.0], [20000.0, 4600.0, 5000.0, 500.0, 30000.0]]
    vote(doc, [rows, *others])
    assert [line["amount"] for line in doc["lines"]] == [20000, 4000, 5000, 500]
    assert doc["issues"] == [] and mismatch(doc)  # the total stays as it was printed
    # Paise that every reading agrees on are printed on the page.
    doc = documents(BILL.replace("4,000.00", "4,000.50").replace("29,500", "30,000"))[0]
    vote(doc, [rows, rows])
    assert doc["lines"][1]["amount"] == 4000.5 and doc["issues"]


TAXED = """TAX INVOICE
Invoice No: G7
Description Amount
Nursing charges 2,700.00
Medicines 4,305.00
GST 205.00
Invoice total 7,005.00"""


def test_a_tax_already_inside_the_rows_is_not_charged_again():
    # Two rows are too few to prove the table on one reading, but every reading agrees.
    doc = documents(TAXED)[0]
    vote(doc, [[2700.0, 4305.0, 205.0, 7005.0], [2100.0, 4305.0, 205.0, 7005.0]])
    assert [line["amount"] for line in doc["lines"]] == [2700, 4305] and not mismatch(doc)


def test_a_digit_is_repaired_on_the_second_page_of_a_bill_too():
    # Brought forward 24,000 + pharmacy 5,000 + gloves 500 = 29,500.
    page = SECOND.replace("Pharmacy 5,000.00", "Pharmacy 5,000.00 5,900.00")
    doc = documents(page)[0]
    assert doc["lines"][0]["amount"] == 5900 and mismatch(doc)
    repair_digit(doc)
    assert doc["lines"][0]["amount"] == 5000 and not mismatch(doc)
    # A bill that adds up, or has no total, is left alone.
    for text in (SECOND, SECOND.replace("\nTOTAL 29,500.00", "")):
        doc = documents(text)[0]
        before = [dict(line) for line in doc["lines"]]
        repair_digit(doc)
        assert doc["lines"] == before


@pytest.mark.parametrize("amount, issues", [("20,000.00", []), ("20,800.00", [CONTRADICTED])])
def test_quantity_times_rate_below_a_name_must_be_its_amount(amount, issues):
    bill = f"""FINAL BILL
Bill No: Z9
Particulars Amount
Private room {amount}
4 x 5,000.00
Nursing charges 4,800.00
4 x 1,200.00
TOTAL 24,800.00"""
    assert documents(bill)[0]["issues"] == issues


def test_an_amount_in_front_moves_only_when_its_rate_divides_it():
    moved = "Pharmacy 2 2,500.00 5,000.00"
    assert amount_last("5,000.00 Pharmacy 2 2,500.00") == moved
    # 700 cannot be the rate of 5,000, so we cannot tell which figure is the amount.
    unclear = "5,000.00 Pharmacy 3 700.00"
    assert amount_last(unclear) == unclear


@pytest.mark.parametrize("row", ["Less discount 500.00", "Concession 500.00"])
def test_a_reduction_among_the_charges_is_not_a_charge(row):
    doc = documents(BILL.replace("Gloves", row + "\nGloves"))[0]
    assert [line["amount"] for line in doc["lines"]] == [20000, 4000, 5000, 500]
    assert "Check advance or discount on the bill" in doc["issues"]


def test_a_tax_of_nothing_is_nothing_and_a_zero_beside_money_was_misread():
    assert documents(BILL.replace("Gloves", "GST 0.00\nGloves"))[0]["issues"] == []
    lost = documents(BILL.replace("Pharmacy 5,000.00", "Pharmacy 5,000.00 0.00"))[0]
    assert UNREADABLE in lost["issues"] and len(lost["lines"]) == 3


def test_a_date_that_only_the_model_read_never_accuses():
    pages = documents(BILL.replace("Admitted: 2026-06-15\n", ""), SUMMARY)
    pages[1]["observations"]["admission_date"]["unseen"] = True
    data = combine(pages, MEMBER | dict(FirstPolicyStartDate="2026-06-16"), {})
    assert data["flags"] == []
    assert "Confirm the dates, which only the model could read" in data["issues"]


def test_only_the_discharge_page_tells_the_story_and_from_the_first_detail():
    page = documents("Injury clinic\n" + SUMMARY)[0]
    assert story(page).startswith("Name: Example Person")
    assert "Pneumonia" in story(page)
    assert story(documents(BILL)[0]) == ""


def test_a_patients_own_name_wins_over_a_relative_on_another_page():
    other = SUMMARY.replace("Example Person", "Someone Else")
    data = claim(other, BILL, SUMMARY)
    assert data["fields"]["patient_name"] == "Example Person"
    assert data["flags"] == ["name_age_mismatch"]


@pytest.mark.parametrize("sure, flags", [(80, ["impossible_dates"]), (79, [])])
def test_only_a_clearly_read_impossible_date_is_evidence(sure, flags):
    text = BILL.replace("Admitted: 2026-06-15", "Admitted: 31/02/2026")
    rows = [dict(text=line, y=1, h=5, confidence=98) for line in text.splitlines()]
    rows[4]["confidence"] = sure
    data = combine([parse(rows, 0), documents("", SUMMARY)[1]], MEMBER, {})
    assert data["flags"] == flags


def test_a_bare_number_in_the_corner_is_the_bill_number_only_on_a_bill():
    def corner(text):
        rows = [dict(text=line, y=1, h=5) for line in text.splitlines()]
        rows[1] |= dict(text="No. PVH-IP/10447", cells=[[0, "No. PVH-IP/10447", 90]])
        return parse(rows, 0)["observations"].get("bill_number", {}).get("value")

    assert corner(BILL) == "PVH-IP/10447"
    assert corner(SUMMARY) is None


def spaced(text, *tops):
    """The same page with each row at its own height."""
    return [dict(text=line, y=y, h=20) for line, y in zip(text.splitlines(), tops, strict=True)]


def test_a_hole_in_the_table_is_our_lost_row_and_not_a_forged_total():
    # The pharmacy row is missing, so the rest no longer adds up to 29,500.
    bill = BILL.replace("Pharmacy 5,000.00\n", "").replace("Gloves", "X-ray 0500.00\nGloves")
    even = [30 * row for row in range(13)]
    hole = even[:10] + [330, 360, 390]
    clean = documents(SUMMARY)[0]
    for tops, flags in ((even, ["total_mismatch"]), (hole, [])):
        data = combine([parse(spaced(bill, *tops), 0), clean], MEMBER, {})
        assert data["flags"] == flags, tops
        assert ("Bill rows could not all be read, so check the total" in data["issues"]) == (not flags)


def test_another_page_can_correct_an_impossible_discharge():
    wrong = BILL.replace("Discharged: 2026-06-17", "Discharged: 2026-06-07")
    data = claim(wrong, SUMMARY)
    assert data["flags"] == ["impossible_dates"]
    assert data["fields"]["discharge_date"] == "2026-06-17"
    note = "Page 1 prints discharge 2026-06-07, before admission; another document gives"
    assert data["notes"] == [note + " 2026-06-17"]


def test_an_advance_printed_above_the_total_does_not_explain_a_lower_net():
    bill = BILL.replace("TOTAL", "Advance receipt no. 12\nTOTAL") + "\nNet payable 28,000.00"
    assert "Check advance or discount on the bill" in documents(bill)[0]["issues"]
    bill = BILL + "\nAdvance paid 1,500.00\nNet payable 28,000.00"
    assert "Check advance or discount on the bill" not in documents(bill)[0]["issues"]
