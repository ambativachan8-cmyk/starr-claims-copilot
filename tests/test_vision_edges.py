"""The second reader on split bills, dates, room rates and smudged digits."""

from copy import deepcopy

import pytest

from app import vision
from app.combine import combine
from app.extract import mismatch
from tests.test_reader_edges import FIRST, SECOND
from tests.test_rules import BILL, MEMBER, SUMMARY, documents
from tests.test_vision import LINES, TRANSCRIPT



def merged(text, **answer):
    doc = documents(text)[0]
    vision.merge(doc, deepcopy(TRANSCRIPT | answer))
    return doc


def test_each_page_of_a_split_bill_is_checked_against_its_own_subtotal():
    # OCR lost the name beside one amount on each page.
    first = merged(FIRST.replace("Nursing charges 4", "4"), lines=LINES[:2], total=None)
    second = merged(SECOND.replace("Pharmacy 5", "5"), lines=LINES[2:])
    assert [line["amount"] for line in first["lines"]] == [20000, 4000]
    assert first["total"]["carried"] and not mismatch(first)
    assert [line["amount"] for line in second["lines"]] == [5000, 500]
    assert second["brought"] == 24000 and not mismatch(second)
    data = combine([first, second, documents(SUMMARY)[0]], MEMBER, {})
    assert data["flags"] == [] and data["issues"] == []
    assert data["fields"]["total_billed"] == 29500


@pytest.mark.parametrize("said, unseen", [("2026-06-15", False), ("2026-06-16", True)])
def test_a_date_the_scan_shows_anywhere_was_seen_twice(said, unseen):
    # "Adm" is no label we know, so only the model can say what this date is.
    text = BILL.replace("Admitted: 2026-06-15", "Adm. dt 15/06/2026")
    doc = merged(text, admission_date=said)
    assert doc["observations"]["admission_date"]["value"] == said
    assert doc["observations"]["admission_date"].get("alone") == unseen


def test_a_value_two_readers_saw_stands_and_any_other_may_be_replaced():
    for alone, kept in ((False, "2026-06-15"), (True, "2026-06-10")):
        doc = documents(BILL)[0]
        doc["observations"]["admission_date"]["alone"] = alone
        vision.merge(doc, dict(kind="bill", admission_date="2026-06-10"))
        assert doc["observations"]["admission_date"]["value"] == kept
        assert doc["observations"]["admission_date"]["alone"] == alone


BROKEN = BILL.replace("Room: Single @ Rs 10,000/day x 2\n", "").replace("Pharmacy 5", "5")


@pytest.mark.parametrize(
    "rate, quantity, room",
    [("10,000.00", 2, (10000, 2)), ("9,000.00", 2, None), ("10,000.00", None, None)],
)
def test_a_room_rate_needs_its_days_to_make_the_printed_rent(rate, quantity, room):
    text = BROKEN.replace("TOTAL", "Single bed 9,000.00 10,000.00 a day\nTOTAL")
    lines = [dict(LINES[0], rate=rate, quantity=quantity), *LINES[1:]]
    doc = merged(text, lines=lines)
    found = doc.get("room") or {}
    assert ((found.get("rate"), found.get("days")) == room) if room else "rate" not in found


@pytest.mark.parametrize("other, alone", [("Gloves 500.00", False), ("Gloves 509.00", True)])
def test_an_amount_the_model_saw_needs_one_of_the_two_readers(other, alone):
    doc = documents(BROKEN.replace("Gloves 500.00", "Gloves 509.00"))[0] | dict(elsewhere=[other])
    vision.merge(doc, deepcopy(TRANSCRIPT))
    assert doc["lines"][-1]["amount"] == 500 and doc["lines"][-1]["alone"] == alone


def test_a_total_that_only_the_model_saw_is_for_an_officer():
    doc = merged(BROKEN.replace("TOTAL 29,500.00", "TOTAL"))
    assert doc["total"]["amount"] == 29500 and doc["total"]["alone"]
    # A total that a page reader saw as well needs nobody.
    assert not merged(BROKEN)["total"]["alone"]


@pytest.mark.parametrize("spoil", [dict(label=""), dict(amount=None), dict(amount="none")])
def test_one_unusable_line_leaves_the_bill_as_it_was(spoil):
    before = documents(BROKEN)[0]
    doc = merged(BROKEN, lines=[*LINES[:3], LINES[3] | spoil])
    assert doc["lines"] == before["lines"] and doc["issues"] == before["issues"]


def test_headings_and_zeros_in_a_transcript_are_no_charges():
    extra = [dict(label="Sub total", amount="24,000.00"), dict(label="GST", amount="0.00")]
    doc = merged(BROKEN, lines=[*LINES[:2], *extra, *LINES[2:]])
    assert [line["amount"] for line in doc["lines"]] == [20000, 4000, 5000, 500]


def test_a_page_ocr_could_not_name_takes_the_models_kind():
    doc = merged("~~ ~~", kind="prescription", lines=None, total=None)
    assert doc["kind"] == "prescription"
    assert merged("~~ ~~", kind="ledger", lines=None, total=None)["kind"] == "other"
    assert merged(BILL, kind="discharge")["kind"] == "bill"
