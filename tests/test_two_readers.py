"""Only what both page readers read alike may be paid, reject or accuse. The papers are invented."""

import cv2
import numpy as np
import pytest

from app import config, readings
from app.combine import combine
from app.pages import read_again
from app.pipeline import analyze
from app.readings import printed, unclear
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
