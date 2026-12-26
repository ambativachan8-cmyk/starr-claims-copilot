"""Only what both page readers read alike may be paid, reject or accuse. The papers are invented."""

import cv2
import numpy as np
import pytest

from app import config, readings, vision
from app.combine import combine
from app.pages import read_again
from app.pipeline import analyze
from app.readings import printed, unclear
from app.rules import adjudicate
from scripts.sample_policy import policy
from tests.test_rules import BILL, MEMBER, SUMMARY
from tests.test_robustness import photo


def rows(text):
    lines = enumerate(text.splitlines())
    return [dict(text=t, y=i * 30, h=20, cells=[(0, t, 300)], confidence=95) for i, t in lines]


def two(monkeypatch, first, second, page=0):
    """What the desk keeps of a page that the two readers read like this."""
    monkeypatch.setattr(readings, "read_page", lambda image: (rows(first), b""))
    monkeypatch.setattr(readings, "read_again", lambda jpeg: rows(second))
    return readings.read_document(np.full((40, 40), 255, np.uint8), page)[0]


def questions(monkeypatch, bill=BILL, summary=SUMMARY):
    """The issues and flags when the second reader reads the papers like this."""
    docs = [two(monkeypatch, BILL, bill), two(monkeypatch, SUMMARY, summary, 1)]
    found = combine(docs, MEMBER, {})
    return found["issues"], found["flags"]


def test_two_readers_that_agree_ask_nothing(monkeypatch):
    assert questions(monkeypatch) == ([], [])


@pytest.mark.parametrize(
    "bill, summary, field, page",
    [
        # The row and the total are misread alike, so the sum check sees nothing.
        (("5,000.00", "8,000.00", "29,500", "32,500"), (), "The bill amount for Pharmacy", 0),
        (("29,500", "29,800"), (), "The bill total", 0),
        (("Pharmacy", "Attendant charges"), (), "The bill amount for Pharmacy", 0),
        (("Z9", "Z7"), (), "The bill number", 0),
        ((), ("Pneumonia", "Cataract"), "The diagnosis", 1),
    ],
)
def test_whatever_only_one_reader_saw_is_named(monkeypatch, bill, summary, field, page):
    texts = []
    for text, changes in ((BILL, bill), (SUMMARY, summary)):
        for old, new in zip(changes[::2], changes[1::2]):
            assert old in text
            text = text.replace(old, new)
        texts.append(text)
    issues, flags = questions(monkeypatch, *texts)
    assert any(issue == unclear(field, dict(page=page)) for issue in issues)
    assert flags == []


@pytest.mark.parametrize("field, printed", [("admission", "06-15"), ("discharge", "06-17")])
def test_a_date_that_no_page_shows_to_both_readers_is_named(monkeypatch, field, printed):
    other = [text.replace(printed, printed[:3] + "10") for text in (BILL, SUMMARY)]
    issues, flags = questions(monkeypatch, *other)
    assert any(issue.startswith(f"The {field} date on page") for issue in issues) and not flags


def test_one_reader_never_accuses(monkeypatch):
    # Each of these would raise a flag if both readers had seen it.
    wrong = BILL.replace("29,500", "39,500").replace("Age: 61", "Age: 31")
    docs = [two(monkeypatch, wrong, BILL), two(monkeypatch, SUMMARY, SUMMARY, 1)]
    found = combine(docs, MEMBER, {})
    assert found["flags"] == [] and found["issues"]


def test_a_bill_without_a_printed_total_is_a_question(monkeypatch):
    bill = BILL.replace("TOTAL 29,500.00", "")
    docs = [two(monkeypatch, bill, bill), two(monkeypatch, SUMMARY, SUMMARY, 1)]
    issues = combine(docs, MEMBER, {})["issues"]
    assert issues == ["The bill total was not found from page 1 on. Ask for the page that prints it"]


@pytest.mark.parametrize(
    "field, value, text, alike",
    [
        ("patient_name", "Sunita Pillai", "Name: SunitaPillai", True),
        ("patient_name", "Sunita Pilla", "Name: Sunita Pillai", False),
        ("patient_name", "Naveen Iyer", "Name: Naveen lyer", True),
        ("bill_number", "SUN/2026/641", "Bill No: SUN/2026/64153", False),
        ("bill_number", "SUN/2026/64153", "Bill No: SUN/2O26/64I53", True),
        ("age", "61", "Age / Sex: 61/M", True),
        ("age", "61", "Age / Sex: 161/M", False),
        ("admission_date", "2026-06-15", "Admitted 15 Jun 2026", True),
        ("admission_date", "2026-06-15", "Admitted 16 Jun 2026", False),
        ("procedure", "Phacoemulsification with IOL", "Phacoemulsificationwith lOL", True),
        ("diagnosis", "Pneumonia", "Diagnosis: Pneumania", True),
        ("diagnosis", "Hypertension", "Diagnosis: Hypotension", False),
    ],
)
def test_what_counts_as_read_alike(field, value, text, alike):
    assert printed(field, value, text) == alike


@pytest.mark.parametrize(
    "ours, theirs, amount",
    [("5,000.60", "5,000.00", 5000), ("5 , 000.00", "5,000.00", 5000), ("5,000.00", "5,000", 5000)],
)
def test_a_speck_is_no_different_amount(monkeypatch, ours, theirs, amount):
    doc = two(monkeypatch, BILL.replace("5,000.00", ours), BILL.replace("5,000.00", theirs))
    assert not doc["lines"][2]["alone"] and doc["lines"][2]["amount"] == amount
    assert not doc["issues"]


def test_the_reader_that_knows_the_expense_names_it(monkeypatch):
    doc = two(monkeypatch, BILL.replace("Pharmacy", "Phxrwzcy"), BILL)
    assert doc["lines"][2]["label"] == "Pharmacy" and not doc["lines"][2]["alone"]


def test_the_two_readers_are_different_programs(monkeypatch):
    """The real ones, on one shaky photo. The second needs no network and no other machine."""
    monkeypatch.setattr(config, "VISION_ENABLED", False)
    blurred = [cv2.GaussianBlur(np.ascontiguousarray(photo(t)), (0, 0), 2) for t in (BILL, SUMMARY)]
    files = [cv2.imencode(".png", page)[1].tobytes() for page in blurred]
    result, trace, _ = analyze(files, lambda: MEMBER, {}, lambda index, jpeg: None)
    # The policy PDFs are private, so a public copy of this repository runs without them.
    assert set(trace["issues"]) <= {"Verify policy wording and plan"}
    assert result["fields"]["total_billed"] == 29500
    assert read_again(cv2.imencode(".jpg", np.full((400, 400), 255, np.uint8))[1].tobytes()) == []


SLIP = """Example Hospital Pharmacy
IP MEDICINE ISSUE SLIP
Patient: Example Person
Medicine Amount
IV antibiotics 3,000.00
IV fluids 2,000.00
Slip total 5,000.00
Already charged in IP bill No: Z9 under pharmacy"""


@pytest.mark.parametrize("bill_first", [True, False])
def test_a_slip_that_lists_one_row_of_the_bill_is_not_charged_again(monkeypatch, bill_first):
    papers = [BILL, SLIP] if bill_first else [SLIP, BILL]
    docs = [two(monkeypatch, text, text, page) for page, text in enumerate([*papers, SUMMARY])]
    bundle = combine(docs, MEMBER, {})
    assert bundle["issues"] == [] and sum(line["amount"] for line in bundle["lines"]) == 29500


def test_a_slip_with_gloves_goes_to_an_officer(monkeypatch):
    slip = SLIP.replace("IV fluids", "Gloves")
    docs = [two(monkeypatch, t, t, page) for page, t in enumerate([BILL, slip, SUMMARY])]
    assert "Conflicting versions of one invoice" in combine(docs, MEMBER, {})["issues"]


RECEIPT = """Example Hospital
RECEIPT
Receipt no. R-3212 Date: 2026-06-15
Received with thanks from Example Person
the sum of Rs 10,000.00 (Rupees Ten Thousand only)
towards advance against bill no Z9. Mode: UPI"""


def test_an_advance_receipt_is_not_a_bill_that_lost_its_rows(monkeypatch):
    docs = [two(monkeypatch, t, t, page) for page, t in enumerate([BILL, RECEIPT, SUMMARY])]
    assert docs[1]["kind"] == "other" and combine(docs, MEMBER, {})["issues"] == []
    # A bill page that also acknowledges the advance is still a bill.
    joined = two(monkeypatch, BILL + "\n" + RECEIPT, BILL + "\n" + RECEIPT)
    assert joined["kind"] == "bill" and len(joined["lines"]) == 4


def swap(text, *changes):
    for old, new in zip(changes[::2], changes[1::2]):
        assert old in text
        text = text.replace(old, new)
    return text


def outcome(monkeypatch, *pages, member=None):
    """The whole proposal when each page is given as (first reader, second reader)."""
    member = MEMBER | (member or {})
    docs = [two(monkeypatch, *texts, page) for page, texts in enumerate(pages)]
    return adjudicate(combine(docs, member, {"z7": "EARLIER"}), member, policy(member["Plan"], ()))[0]


BOTH = (SUMMARY, SUMMARY)
ONE_ROW = [
    swap(text, f"{first}: 2026-06-15\n", f"{first}: 2026-06-15 ")
    for text, first in ((BILL, "Admitted"), (SUMMARY, "admission"))
]
LATE = [swap(text, "2026-06-15", "2026-06-17") for text in ONE_ROW]
DAYS = swap(BILL, "Room: Single @ Rs 10,000/day x 2\n", "", "Room rent", "Room rent 2 days")
RECENT = dict(FirstPolicyStartDate="2025-06-15")
NIGHT = swap(SUMMARY, "2026-06-15", "2026-06-15 18:20", "2026-06-17", "2026-06-16 13:40")
NIGHT_BILL = swap(BILL, "2026-06-17", "2026-06-16", "10,000/day x 2", "20,000/day x 1")


@pytest.mark.parametrize(
    "pages, member",
    [
        # Neither reader has the whole name, and one of them lost its label.
        ([(BILL, BILL), (swap(SUMMARY, "Name: Example Person", "Nm Exarnple Pers0n"),
                         swap(SUMMARY, "Diagnosis:", "Dgns", "Example Person", "Exampie Porson"))], {}),
        ([(BILL, BILL + "\nDiscount 3,000.00\nNet payable 26,500.00"), BOTH], {}),
        ([(BILL, BILL + "\nGrand total 39,500.00"), BOTH], {}),
        # In one row the other reader's discharge date stood in for the admission date.
        ([(LATE[0], ONE_ROW[0]), (LATE[1], ONE_ROW[1])], {}),
        ([(swap(BILL, "Z9", "SUN/2026 |64153"), swap(BILL, "Z9", "SUN/2026/64153")), BOTH], {}),
        ([(swap(BILL, "Example Person", "Example"), BILL), BOTH], {}),
        ([(swap(BILL, "Single", "ICU"), BILL), BOTH], {}),
        ([(swap(BILL, "10,000/day x 2", "5,000/day x 4"), BILL), BOTH], {}),
        ([(swap(DAYS, "2 days", "4 days"), DAYS), BOTH], {}),
        ([(BILL, BILL), (swap(SUMMARY, "Pneumonia", "Hernia"),
                         swap(SUMMARY, "Pneumonia", "Inguinal hernia"))], RECENT),
        # The first number belongs to an earlier claim. One reader must not accuse.
        ([(swap(BILL, "Z9", "Z7"), BILL), BOTH], {}),
        ([(swap(BILL, "29,500.00", "39,500.00"), swap(BILL, "29,500.00", "")), BOTH], {}),
        ([(NIGHT_BILL, NIGHT_BILL), (NIGHT, swap(NIGHT, "13:40", "18:40"))], {}),
    ],
)
def test_what_one_reader_misread_or_missed_becomes_a_question(monkeypatch, pages, member):
    result = outcome(monkeypatch, *pages, member=member)
    assert result["decision"] == "query" and result["fraud_flags"] == []


def test_a_date_that_no_calendar_has_needs_both_readers(monkeypatch):
    june = [swap(t, "2026-06-15", "28 Jun 2026", "2026-06-17", "31 Jun 2026") for t in (BILL, SUMMARY)]
    right = [swap(text, "31 Jun", "30 Jun") for text in june]
    assert outcome(monkeypatch, *zip(june, right))["fraud_flags"] == []
    assert outcome(monkeypatch, *zip(june, june))["fraud_flags"] == ["impossible_dates"]


def test_day_care_seen_by_one_reader_is_asked(monkeypatch):
    bill, plain = (swap(t, "2026-06-15", "2027-06-16", "2026-06-17", "2027-06-17") for t in (BILL, SUMMARY))
    plain = swap(plain, "Pneumonia", "Ureteric stone\nProcedure: Ureteroscopy")
    bill = swap(bill, "10,000/day x 2", "20,000/day x 1")
    summary = "DISCHARGE SUMMARY\nDay care admission" + plain.removeprefix("DISCHARGE SUMMARY")
    young = dict(DateOfBirth="1966-06-15")
    assert outcome(monkeypatch, (bill, bill), (summary, plain), member=young)["decision"] == "query"
    assert outcome(monkeypatch, (bill, bill), (summary, summary), member=young)["decision"] != "query"


def test_a_speck_after_the_diagnosis_asks_nothing(monkeypatch):
    dirty = swap(SUMMARY, "Pneumonia", "Pneumonia . : eaters 7")
    assert outcome(monkeypatch, (BILL, BILL), (dirty, SUMMARY))["decision"] == "partial"


def test_the_model_clears_an_amount_only_under_the_same_expense(monkeypatch):
    doc = two(monkeypatch, BILL, swap(BILL, "Pharmacy", "Attendant charges"))
    rows_seen = [("Room rent", "20000"), ("Attendant charges", "5000"), ("Gloves", "500")]
    vision.merge(doc, dict(kind="bill", total="29500", lines=[dict(label=l, amount=a) for l, a in rows_seen]))
    assert [line["alone"] for line in doc["lines"]] == [False, False, True, False]


def test_a_smudged_page_with_one_legible_name_is_not_passed_over(monkeypatch):
    first = "Patient: Example Person\nxq zzkw 88 lorp\nwvvn 6l2 grzz\nqqpl trx"
    second = "Patient: Example Person\nmmn aab 1l\nkjh ddsa 445\npoiu nbv"
    monkeypatch.setattr(readings, "contrast", lambda image: 9)
    assert two(monkeypatch, first, second)["unread"]
    assert not two(monkeypatch, first, first)["unread"]


def test_a_garbled_treatment_still_meets_its_waiting_period(monkeypatch):
    right = swap(SUMMARY, "Pneumonia", "Menorrhagia\nProcedure: Hysterectomy")
    wrong = swap(right, "Hysterectomy", "Hysterectowy")
    for pair in ((wrong, right), (right, wrong)):
        assert outcome(monkeypatch, (BILL, BILL), pair, member=RECENT)["decision"] == "reject"


def test_a_heading_or_an_expense_is_not_a_patient(monkeypatch):
    boxed = swap(SUMMARY, "Name: Example Person\nAge: 61\n", "Patient Age, sex IP number\n")
    wide = swap(boxed, "Patient Age, sex IP number", "Patient name Age / Sex IP No. Policy No. Bill No.")
    assert "patient_name" not in two(monkeypatch, wide, wide)["observations"]
    beside = swap(BILL, "Patient: Example Person", "PATIENT Room rent - Deluxe single 2 10,000.00")
    assert "patient_name" not in two(monkeypatch, boxed, boxed)["observations"]
    assert "patient_name" not in two(monkeypatch, beside, beside)["observations"]


# As Tesseract and RapidOCR read two of the organizer's summaries on the server.
@pytest.mark.parametrize(
    "ours, theirs, asked",
    [
        ("Phacoemulsification with OL", "Phacoemulsificationwith IOL", False),
        ("Phacoemulsification with lIOL", "Phacoemulsification with IOL", False),
        ("Phacoemulsification with IOL", "Cataract surgery", True),
        ("LSCS", "LSGS", True),
    ],
)
def test_one_letter_in_a_known_operation_asks_nothing(monkeypatch, ours, theirs, asked):
    pages = [f"{SUMMARY}\nProcedure: {words}" for words in (ours, theirs)]
    for pair in (pages, pages[::-1]):
        assert two(monkeypatch, *pair)["observations"]["procedure"]["alone"] is asked
