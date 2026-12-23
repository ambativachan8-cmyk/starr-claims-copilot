"""What the seventh blind exam taught. Every bill here is invented again."""

import pytest
from fastapi.testclient import TestClient

from app import clauses, config, vision
from app.combine import combine
from app.database import SessionFactory, create_tables
from app.extract import CONTRADICTED, parse
from app.main import app
from app.models import EvalJob, new_job_id
from app.readings import outvoted
from app.rules import adjudicate
from app.vocabulary import expense
from tests.test_core import policy
from tests.test_rules import MEMBER, SUMMARY, documents

HEAD = "Lakeside Hospital\nBill No: LH/88\nPatient: Example Person\n"


def amounts(doc):
    return [line["amount"] for line in doc["lines"]]


@pytest.mark.parametrize(
    "title", ["Pune - IPD BILL", "CREDIT BILL", "BilNo. 1162", "Bill: LSH/26-88 Dt. 1/6/2026"]
)
def test_every_kind_of_bill_is_a_bill(title):
    page = documents(f"Lakeside Hospital\n{title}\nNursing 4,000.00\nTotal 4,000.00")[0]
    assert page["kind"] == "bill"


def test_a_break_up_of_the_bill_is_not_a_second_bill():
    text = "Break-up only. These items are already included in the abstract on page 1.\n"
    text += "Particulars Qty Rate Amount\nTablet A 2 50.00 100.00\nTotal 100.00"
    assert documents(text)[0]["kind"] == "other"


def cells(*columns):
    """A row of (left edge, text) cells."""
    placed = [[left, text, left + 9 * len(text)] for left, text in columns]
    return dict(text=" ".join(text for _, text in columns), cells=placed, h=20, confidence=95)


def test_two_tables_beside_each_other_are_read_one_after_the_other():
    rows = [
        cells((0, "Lakeside Hospital - IPD BILL")),
        cells((0, "Bill: LSH/26-88"), (700, "Patient: Example Person")),
        cells((0, "Particulars"), (400, "Rs."), (700, "Particulars"), (1200, "Rs.")),
        cells((0, "Room rent"), (400, "8,000.00"), (700, "Medicines"), (1200, "2,500.00")),
        cells((0, "Nursing"), (400, "1,000.00"), (700, "Companion bed"), (1200, "900.00")),
        cells((700, "Consumables"), (1200, "600.00")),
        cells((0, "Sub-total A"), (400, "9,000.00"), (700, "Sub-total B"), (1200, "4,000.00")),
        cells((0, "Rs. Thirteen Thousand only"), (700, "BILL TOTAL (A + B)"), (1200, "13,000.00")),
    ]
    doc = parse([dict(row, y=30 * i) for i, row in enumerate(rows)], 0)
    assert amounts(doc) == [8000, 1000, 2500, 900, 600]
    assert doc["total"]["amount"] == 13000 and not doc["issues"]
    for line in doc["lines"]:  # The highlight still falls on the printed row.
        assert line["label"] in doc["rows"][line["row"]]["text"]


GROUPED = HEAD + """Description Amount
Professional 5,000.00
Nursing 2,000.00
Doctor visit 3,000.00
Others 1,500.00
Medicines 1,500.00
Total 6,500.00"""


def test_the_head_of_a_group_is_not_charged_again():
    assert amounts(documents(GROUPED)[0]) == [2000, 3000, 1500]
    # A real mismatch must stay one. Here the items do not make up their head.
    forged = documents(GROUPED.replace("Nursing 2,000", "Nursing 2,400"))[0]
    assert sum(amounts(forged)) != 6500


def test_zeros_that_ocr_reads_as_letters_or_eights():
    text = HEAD + "Description Amount\nNursing 2000.00\nLAB: CBC, urine 1500.50\n"
    text += "Medicines 499.50\nGROSS AMOUNT 4000.0e\nCONCESSION 8.00\nNET BILL AMOUNT 4000.00"
    doc = documents(text)[0]
    assert amounts(doc) == [2000, 1500.5, 499.5] and doc["issues"] == []
    # A concession of any size is still an officer's business.
    real = documents(text.replace("CONCESSION 8.00", "CONCESSION 800.00"))[0]
    assert "Check advance or discount on the bill" in real["issues"]


def test_one_misread_digit_cannot_hide_a_forged_total():
    # The rows really add up to 8,000. One reading took 3,000 for 4,000 and so met the total.
    text = HEAD + "Description Amount\nNursing 5,000.00\nMedicines {}\nTotal 9,000.00"
    met = documents(text.format("4,000.00"))[0]
    twice = [5000, 3000, 9000]
    assert outvoted(met, [twice, twice, [5000, 4000, 9000]])
    # A single other reading is the misread one that made us look again.
    assert not outvoted(met, [twice, [5000, 4000, 9000]])
    # Then the second reader decides whether an officer must look.
    lines = [dict(label="Nursing", amount=5000), dict(label="Medicines", amount=3000)]
    for other_size, doubt in (("Medicines 3,000.00", True), ("Medicines 4,000.00", False)):
        doc = documents(text.format("4,000.00"))[0] | dict(elsewhere=[other_size])
        vision.merge(doc, dict(kind="bill", lines=lines, total=9000))
        assert amounts(doc) == [5000, 4000] and bool(doc["issues"]) is doubt


@pytest.mark.parametrize(
    "label, kind",
    [
        ("Companion bed", "excluded"),
        ("Relative meals (canteen)", "excluded"),
        ("MRD / file charges", "excluded"),
        ("Personal hygiene kit", "excluded"),
        ("STD / local calls", "excluded"),
        ("Duty medical officer round", "linked"),
        ("RL / NS 500ml", "covered"),
        ("Private room rent", "room"),
        ("Record room charges", "excluded"),
        ("Ward sister care", "linked"),
        ("Sister-in-law stay", "unknown"),
        # The policy names none of these, so nobody but an officer may settle them.
        ("Physiotherapy", "unknown"),
        ("Ambulance", "unknown"),
        ("Registration", "unknown"),
    ],
)
def test_everyday_names_of_the_policy_items(label, kind):
    assert expense(label) == kind


BILL = HEAD + """Admission: 15/06/2026 Discharge: 17/06/2026
Description Amount
Nursing 20,000.00
Pharmacy 19,000.00
Spill cloth 1,000.00
Total 40,000.00"""


def judge(monkeypatch, *answers, bill=BILL, model="hosted"):
    asked = []

    def answer(guide, examples, question, schema, **_):
        asked.append(question)
        return answers[len(asked) - 1]

    monkeypatch.setattr(config, "READER_MODEL", model)
    monkeypatch.setattr(clauses, "ask", answer)
    terms = policy()
    data = combine(documents(bill, SUMMARY), MEMBER, {})
    result, trace = adjudicate(data, MEMBER, terms, clauses.interpret_unknown(data, terms))
    return result, [i for i in trace["issues"] if "clause suggested" in i], trace, asked


def test_answers_that_agree_settle_a_small_line(monkeypatch):
    result, doubt, trace, asked = judge(monkeypatch, "covered", "consumables", "yes")
    assert not doubt and result["payable_amount"] == 36000  # 10% co-pay at 61
    assert "“consumables”" in trace["lines"][-1]["reason"]
    result, doubt, trace, _ = judge(monkeypatch, "excluded", "toiletries", "yes")
    assert not doubt and result["payable_amount"] == 35100
    assert trace["lines"][-1]["codes"] == ["5.1"]


@pytest.mark.parametrize(
    "others", [["none"], ["toiletries", "yes"], ["consumables", "no"]]
)
def test_an_answer_that_does_not_agree_needs_an_officer(monkeypatch, others):
    result, doubt, *_ = judge(monkeypatch, "covered", *others)
    assert doubt and result["decision"] == "query"


def test_a_large_line_or_a_room_needs_an_officer_whatever_the_model_says(monkeypatch):
    large = BILL.replace("Spill cloth 1,000", "Spill cloth 3,000").replace("40,000", "42,000")
    result, doubt, *_ = judge(monkeypatch, "covered", "consumables", "yes", bill=large)
    assert doubt and result["decision"] == "query"
    result, doubt, _, asked = judge(monkeypatch, "room")
    assert doubt and len(asked) == 1


def test_only_names_printed_in_this_policy_are_offered(monkeypatch):
    *_, asked = judge(monkeypatch, "covered", "consumables", "yes")
    names = asked[1].split("\n")[0].removeprefix("Names: ").split("; ")
    text = " ".join(clause["text"] for clause in policy()["clauses"].values() if "text" in clause)
    assert "toiletries" in names and all(name.lower() in text.lower() for name in names)


def test_a_date_the_model_shares_with_another_page_corrects_a_misread_one(monkeypatch):
    # OCR read the 15/06 of the bill as 20/06 with confidence. The summary prints 15/06.
    bill = BILL.replace("15/06/2026", "20/06/2026")
    seen = dict(kind="bill", admission_date="15/06/2026")
    monkeypatch.setattr(vision, "look", lambda *_, **__: seen)
    docs = documents(bill, SUMMARY)
    assert vision.read_again(docs, [b"", b""]) == 2
    assert docs[0]["observations"]["admission_date"]["value"] == "2026-06-15"
    # A date that no other page prints does not replace what OCR read clearly.
    seen = dict(kind="bill", admission_date="16/06/2026")
    docs = documents(bill, SUMMARY)
    vision.read_again(docs, [b"", b""])
    assert docs[0]["observations"]["admission_date"]["value"] == "2026-06-20"


def test_the_bill_confirms_an_operation_only_the_model_could_read(monkeypatch):
    read = dict(kind="discharge", procedure="Laparoscopic appendicectomy under G.A.")
    monkeypatch.setattr(vision, "look", lambda *_, **__: read)
    for item, sure in (("Surgeon fee - lap appendicectomy", True), ("Surgeon fee", False)):
        docs = documents(BILL.replace("Nursing", item), SUMMARY)
        vision.read_again(docs, [b"", b""])
        doubts = combine(docs, MEMBER, {})["issues"]
        assert ("Confirm the procedure on the page" not in doubts) is sure


@pytest.mark.parametrize("taken_off, sure", [("900.00", True), ("700.00", False)])
def test_a_discount_printed_inside_its_row_explains_the_amount(taken_off, sure):
    text = HEAD + "Description Qty Rate Gross Disc Net\n"
    text += f"Nursing 1 9000.00 9000.00 10% {taken_off} 8100.00\n"
    text += "Medicines 1 4000.00 4000.00 0% 0.00 4000.00\nTotal 12100.00"
    doc = documents(text)[0]
    doc["issues"] = [CONTRADICTED]
    lines = [
        dict(label="Nursing", quantity=1, rate=9000, amount=8100),
        dict(label="Medicines", quantity=1, rate=4000, amount=4000),
    ]
    vision.merge(doc, dict(kind="bill", lines=lines, total=12100))
    assert [line["amount"] for line in doc["lines"]] == [8100, 4000]
    assert (doc["issues"] == []) is sure


@pytest.mark.parametrize("rate, sure", [(900, True), (950, False)])
def test_rows_that_all_multiply_out_clear_a_misread_rate(rate, sure):
    text = HEAD + "Description Qty Rate Amount\nNursing 2 600.200 1200.00\n"
    text += "Doctor visit 2 900.80 1800.00\nMedicines 1 4000.00 4000.00\nTotal 7000.00"
    doc = documents(text)[0]
    assert CONTRADICTED in doc["issues"]
    lines = [
        dict(label="Nursing", quantity=2, rate=600, amount=1200),
        dict(label="Doctor visit", quantity=2, rate=rate, amount=1800),
        dict(label="Medicines", quantity=1, rate=4000, amount=4000),
    ]
    vision.merge(doc, dict(kind="bill", lines=lines, total=7000))
    assert (CONTRADICTED not in doc["issues"]) is sure


def test_the_officer_sees_which_policy_item_a_small_expense_was_matched_to(monkeypatch):
    result, _, trace, _ = judge(monkeypatch, "covered", "consumables", "yes")
    create_tables()
    key = new_job_id()
    job = dict(id=key, fingerprint=key, claim_id="SEVEN", policy_number="SEVEN", file_urls=[])
    trace |= dict(docs=documents(BILL, SUMMARY), times={})
    with SessionFactory.begin() as session:
        session.add(EvalJob(**job, channel="desk", status="ready", result=result, trace=trace))
    page = TestClient(app, base_url="http://127.0.0.1").get(f"/review/{key}").text
    assert "Matched to “consumables” in the policy" in page
    assert "Needs your confirmation" not in page
