"""Reading faults behind needless referrals. Every bill is invented and worked out by hand."""

import cv2
import numpy as np
import pytest

from app import extract, readings
from app.extract import REPAIRED, headline, mismatch, parse, read_value, restore_times
from app.readings import balancing, repair_digit, vote
from tests.test_bill_traps import settle
from tests.test_rules import documents

HEAD = """FINAL BILL
Bill No: Z9
Patient: Example Person
Admitted: 2026-06-15
Discharged: 2026-06-17
"""


def page(*lines, kind_row="FINAL BILL"):
    """Rows of (left, text, right) cells, as OCR gives them for a page with columns."""
    rows = [dict(text=kind_row, y=0, h=20, cells=[(0, kind_row, 200)])]
    for index, cells in enumerate(lines, 1):
        text = " ".join(cell[1] for cell in cells)
        rows.append(dict(text=text, y=index * 30, h=20, cells=list(cells)))
    return rows


@pytest.mark.parametrize("sign", ["₹", "%", "®", "€", "Rs "])
def test_a_misread_rupee_sign_does_not_hide_the_total(sign):
    doc = documents(HEAD + f"Particulars Amount\nNursing 4,000\nPharmacy 5,000\nTotal {sign}9,000")[0]
    assert doc["total"]["amount"] == 9000 and not mismatch(doc)


def test_a_percentage_is_not_a_rupee_sign():
    doc = documents(HEAD + "Particulars Amount\nPharmacy 5% 1,200\nNursing 800\nTotal 2,000")[0]
    assert [line["amount"] for line in doc["lines"]] == [1200, 800] and not doc["issues"]


def test_a_side_panel_number_is_no_charge_when_the_column_adds_up():
    # 2,700 + 4,200 + 350 = 7,250. The patient's number stands in another column.
    doc = parse(
        page(
            [(0, "Particulars", 90), (300, "Amount", 400)],
            [(0, "Nursing care", 90), (350, "2,700", 400)],
            [(20, "ss", 40), (600, "628057", 700)],
            [(0, "Consultant visit", 90), (350, "4,200", 400)],
            [(0, "Admission kit", 90), (370, "350", 400)],
            [(0, "Total", 50), (320, "% 7,250", 400)],
        ),
        0,
    )
    assert [line["amount"] for line in doc["lines"]] == [2700, 4200, 350]
    assert not mismatch(doc)


def test_a_tilted_photo_puts_the_amount_a_row_below_its_name():
    doc = parse(
        page(
            [(0, "Nursing care", 90)],
            [(0, "aTE", 40), (350, "4,800", 400)],
            [(0, "Physician visit", 90), (600, "110294", 700)],
            [(0, "4l,500", 40), (350, "6,000", 400)],
            [(0, "Telephone", 90)],
            [(0, "1x200", 40), (370, "200", 400)],
            [(0, "Total", 50), (320, "% 11,000", 400)],
        ),
        0,
    )
    assert [(line["label"], line["amount"]) for line in doc["lines"]] == [
        ("Nursing care", 4800),
        ("Physician visit", 6000),
        ("Telephone", 200),
    ]
    # A name above that has its own amount is not borrowed.
    doc = parse(
        page(
            [(0, "Nursing care", 90), (350, "4,800", 400)],
            [(0, "Blurred words", 90), (350, "6,000", 400)],
            [(0, "Telephone", 90), (370, "200", 400)],
            [(0, "Total", 50), (320, "% 11,000", 400)],
        ),
        0,
    )
    assert doc["lines"][1]["label"] == "Blurred words"


def test_a_percent_sign_is_a_times_sign_only_when_the_product_is_printed():
    assert restore_times("ICU bed 2% 9,500 19,000") == "ICU bed 2 x 9,500 19,000"
    assert restore_times("GST 5% 9,500 19,000") == "GST 5% 9,500 19,000"
    icu = HEAD + "Particulars Amount\n19,000/- ICU bed 2% 9,500\n9,000/- Private ward 2% 4,500\n"
    decision, payable, flags, issues = settle(icu + "28,000/- TOTAL")
    # Two stays, each with its own proven rate and both within the limit.
    assert (decision, payable, flags) == ("approve", 28000, []), issues


def test_table_lines_between_quantity_and_rate():
    doc = documents(HEAD + "1 | R01 | Private room | 2] © 4,500 9,000\nSub-total ROOM 9,000")[0]
    # The heading of the table was unreadable, so the row must prove itself.
    assert [(line["amount"], line["rate"]) for line in doc["lines"]] == [(9000, 4500)]
    for row in ("Private room 2 4,500 9,900", "Phone 2 4,500 9,000", "Private room 9,000"):
        assert documents(HEAD + row)[0]["lines"] == []


INVOICE = """Description Qty Gross Disc GST Net
Private room {}
Nursing 2 2,000.00 - Nil - 2,000.00
Invoice total {}"""


def test_a_tax_invoice_gives_the_daily_rate_as_gross_over_quantity():
    doc = documents(HEAD + INVOICE.format("2 9,000.00 - Nil - 9,000.00", "11,000.00"))[0]
    assert doc["lines"][0]["rate"] == 4500 and doc["issues"] == []
    # 9,100 over three days is no whole rate, and 8,000 is not the gross amount.
    for row in ("3 9,100.00 - Nil - 9,100.00", "2 9,000.00 - Nil - 8,000.00"):
        assert "rate" not in documents(HEAD + INVOICE.format(row, "1"))[0]["lines"][0]


TAXED = """TAX INVOICE
Invoice No: G7
Description Qty Gross Disc GST Net
Nursing 3 2,700.00 - Nil - 2,700.00
Medicines 1 4,100.00 - 5% 205.00 4,305.00
Platelet concentrate 1 7,925.00 - Nil - 1,925.00
{}Invoice total 14,930.00"""


@pytest.mark.parametrize(
    "summary, sure",
    [
        ("Taxable + exempt value 14,725.00\nGST 205.00\n", True),
        ("Taxable + exempt value 14,000.00\nGST 205.00\n", False),
        ("GST 205.00\n", False),
        ("", False),
    ],
)
def test_a_total_that_is_printed_twice_confirms_the_repaired_digit(summary, sure):
    # 2,700 + 4,305 + 7,925 = 14,930, and 14,725 + 205 = 14,930.
    doc = documents(TAXED.format(summary))[0]
    repair_digit(doc)
    assert [line["amount"] for line in doc["lines"]] == [2700, 4305, 7925]
    assert (REPAIRED not in doc["issues"]) == sure


def test_the_paise_of_a_tax_row_leave_with_that_row():
    text = TAXED.replace("1,925.00", "7,925.00")
    doc = documents(text.format("GST 205.24\n"))[0]
    assert "Fractional line requires paise review" in doc["issues"]
    vote(doc, [readings.amounts(doc)])
    assert [line["amount"] for line in doc["lines"]] == [2700, 4305, 7925]
    assert doc["issues"] == []


def test_a_reading_without_the_total_still_votes():
    # 3,000 + 500 = 3,500. One reading misread the 3,000, another lost the total.
    assert balancing([[3120, 500, 3500], [3000, 500, None]]) == (3000, 500)
    assert balancing([[3120, 500, None], [3000, 500, None]]) is None


@pytest.mark.parametrize(
    "printed, number",
    [("SVP 6619", "SVP6619"), ("PVH/26 1044", "PVH/261044"), ("DATED 22", None), ("SVP", None)],
)
def test_a_bill_number_of_letters_and_digits_apart(printed, number):
    assert read_value("bill_number", printed) == number


SUMMARY = [
    [(0, "Example City", 90), (600, "Example Person", 700)],
    [(0, "Summary of hospital stay", 200), (600, "Ral", 640)],
    [(30, "e x", 60)],
    [(0, "Acute bronchitis", 150), (600, "41/Male", 700)],
    [(0, "Medical management", 170)],
    [(0, "Cough and fever for one week. Old cataract surgery.", 500)],
]


def test_an_illness_without_a_label_stands_under_the_title():
    rows = page(*SUMMARY, kind_row="Example Hospital")
    seen = parse(rows, 0)["observations"]
    assert seen["diagnosis"]["value"] == "Acute bronchitis" and seen["diagnosis"]["row"] == 4
    assert seen["procedure"]["value"] == "Medical management"


@pytest.mark.parametrize(
    "line",
    [
        "Dlagnosis Cataract",  # a damaged label: its value counts, not the headline
        "Department of Cardiology",
        "Patient Example Person",
        "Admitted with fever. Treated with fluids.",
        "Ward: 4",
    ],
)
def test_other_words_under_the_title_are_no_illness(line):
    rows = page(*SUMMARY[:2], [(0, line, 300)], *SUMMARY[4:], kind_row="Example Hospital")
    assert "Medical management" not in [value for _, value, _ in headline(rows)]
    assert all(value != line for _, value, _ in headline(rows))


def draw(image, text, left, base, size):
    cv2.putText(image, text, (left, base), cv2.FONT_HERSHEY_DUPLEX, size, 0, 2, cv2.LINE_AA)


def test_a_bill_number_in_the_corner_is_read_from_its_half_alone():
    image = np.full((2000, 1450), 255, np.uint8)
    draw(image, "Example Valley Hospital", 60, 130, 1.5)
    draw(image, "No. EVH-IP-26/10447", 1000, 150, 0.9)
    found, row = readings.heading_number(cv2.imencode(".jpg", image)[1].tobytes())
    assert found == "EVH-IP-26/10447" and "EVH" in row["text"]
    blank = np.full((2000, 1450), 255, np.uint8)
    assert readings.heading_number(cv2.imencode(".jpg", blank)[1].tobytes()) is None


def reading(*rows, total="9,000", **facts):
    doc = documents(HEAD + "Particulars Amount\n" + "\n".join(rows) + f"\nTotal {total}")[0]
    for field, value in facts.items():
        doc["observations"][field]["value"] = value
    return doc, b""


def test_an_extra_scrap_must_not_move_the_amounts_to_other_names():
    # The first reading lost the pharmacy. The others gained a scrap of 7 at the top.
    doc, _ = reading("Nursing 4,000", "Surgeon 3,000", "Room rent 2,000", total="9,500")
    ours, scrap = readings.amounts(doc), [7, 4000, 3000, 9500]
    vote(doc, [ours, scrap, scrap])
    assert [line["amount"] for line in doc["lines"]] == [4000, 3000, 2000]


def test_a_row_lost_in_one_reading_comes_back_from_another():
    # 4,000 + 3,000 leaves 2,000 of the 9,000. Another reading saw it beside the pharmacy.
    doc, _ = reading("Nursing 4,000", "Surgeon 3,000")
    readings.restore_row(doc, [reading("Nursing 4,000", "Pharmacy 2,000")])
    assert [line["amount"] for line in doc["lines"]] == [4000, 3000, 2000]
    assert REPAIRED in doc["issues"]


def test_a_lost_row_takes_the_name_printed_just_above_its_amount():
    # 5,000 - 4,000 = 1,000. The other reading left that amount one row below its name.
    heading = [(0, "Particulars", 90), (300, "Amount", 400)]
    total = [(0, "Total", 60), (350, "5,000.00", 400)]
    nursing = [(0, "Nursing", 90), (350, "4,000.00", 400)]
    doc = parse(page(heading, nursing, total), 0)
    name, amount = [(0, "Consumables", 150)], [(0, "Sar", 40), (350, "1,000.00", 400)]
    other = parse(page(heading, nursing, name, amount, total), 0)
    readings.restore_row(doc, [(other, b"")])
    assert [(line["label"], line["amount"]) for line in doc["lines"]][1] == ("Consumables", 1000)


def test_a_forged_total_is_not_explained_by_a_row_we_already_have():
    doc, _ = reading("Nursing 4,000", "Surgeon 3,000", total="11,000")
    readings.restore_row(doc, [reading("Nursing 4,000", "Surgeon 3,000", total="11,000")])
    assert len(doc["lines"]) == 2 and mismatch(doc)


def test_readings_that_disagree_on_a_date_are_not_settled():
    first = reading("Nursing 9,000", discharge_date="2026-06-17")
    second = reading("Nursing 9,000", discharge_date="2028-06-17")
    assert readings.agreed([first]) and not readings.agreed([first, second])
    assert readings.agreed([first, second, first])
    assert readings.fact_votes("discharge_date", [first, second, first])["2026-06-17"] == 2


def test_the_majority_of_the_readings_gives_the_date(monkeypatch):
    from app import pages

    # The first reading has no patient, so the page is read again. Then 2026 meets 2028.
    texts = [HEAD.replace("Patient: Example Person\n", ""), HEAD.replace("06-17", "08-17"), HEAD]
    texts = [text + "Particulars Amount\nNursing 9,000.00\nTotal 9,000.00" for text in texts]
    texts += [texts[2]] * 6

    def fake(image, erase=True):
        lines = texts.pop(0).splitlines()
        return [dict(text=t, y=i * 30, h=20, cells=[]) for i, t in enumerate(lines)], b""

    monkeypatch.setattr(pages, "read_page", fake)
    doc, _ = readings.read_document(np.zeros((40, 40), np.uint8), 0)
    assert doc["observations"]["discharge_date"]["value"] == "2026-06-17"
    assert len(texts) == 6  # Two readings against one settle it.


def test_two_amounts_with_a_comma_between_are_two_amounts():
    assert extract.has_figure("1 x 10,975, 10,975", 10975)
    found = [extract.number(a) for a in extract.re.findall(extract.AMOUNT, "1,20,000 120,000 2,500.50")]
    assert found == [120000, 120000, extract.Decimal("2500.50")]


def test_a_note_about_the_next_page_is_no_charge():
    doc = documents(HEAD + "Page 1 of 2\nParticulars Amount\nNursing 4,000\ncontd. on page 2")[0]
    assert [line["amount"] for line in doc["lines"]] == [4000] and readings.settled(doc)


def test_the_last_page_of_a_bill_must_show_its_total():
    text = HEAD + "Page {} of 2\nParticulars Amount\nNursing 4,000"
    assert readings.settled(documents(text.format(1))[0])
    assert not readings.settled(documents(text.format(2))[0])


def test_a_total_with_a_smudged_leader_is_still_the_total():
    doc = documents(HEAD + "Particulars Amount\nNursing 9,000\nAMOUNT BILLED ~ : : we Rs. 9,000.00")[0]
    assert doc["total"]["amount"] == 9000 and len(doc["lines"]) == 1


def test_a_damaged_label_names_the_value_below_it_only_on_a_summary():
    words = [[(0, "Final Ciagnosis", 200)], [(0, "Acute bronchitis", 200)]]
    seen = parse(page(*words, [(0, "Condition at Discharge", 300)], kind_row="s*mm"), 0)
    assert seen["kind"] == "discharge"
    assert seen["observations"]["diagnosis"]["value"] == "Acute bronchitis"
    # "Diagnostics" above another expense of a bill is no diagnosis.
    bill = [[(0, "Diagnostics", 200)], [(0, "Consumables", 200)]]
    assert "diagnosis" not in parse(page(*bill), 0)["observations"]


PANEL = [
    ("Patient", "Example Person"),
    ("Admission", "15/06/2026"),
    ("Discharge", "17/06/2026"),
    ("Policy number", "S-123"),
    ("Bill serial", "EVH-26/77"),
]
CHARGES = [("Room rent", "9,000.00"), ("Nursing", "2,000.00"), ("Pharmacy", "5,000.00")]


@pytest.mark.parametrize("on_the_right", [False, True])
def test_a_side_panel_is_found_and_read_apart_from_the_table(on_the_right):
    left, table = (1100, 60) if on_the_right else (40, 480)
    image = np.full((2000, 1450), 255, np.uint8)
    draw(image, "Example Hospital", table, 100, 1.4)
    draw(image, "FINAL BILL", table, 180, 1.1)
    draw(image, "Particulars", table, 250, 0.9)
    draw(image, "Amount", table + 700, 250, 0.9)
    for index, (label, value) in enumerate(PANEL):
        draw(image, label, left, 285 + index * 110, 0.7)
        draw(image, value, left, 325 + index * 110, 0.8)
    rows = [*CHARGES, ("Consumables", "1,000.00"), ("Total", "17,000.00")]
    for index, (name, amount) in enumerate(rows):
        draw(image, name, table, 310 + index * 66, 0.9)
        draw(image, amount, table + 700, 310 + index * 66, 0.9)
    doc, _ = readings.read_document(image, 0)
    # 9,000 + 2,000 + 5,000 + 1,000 = 17,000
    assert [line["amount"] for line in doc["lines"]] == [9000, 2000, 5000, 1000]
    facts = {field: item["value"] for field, item in doc["observations"].items()}
    assert facts["bill_number"] == "EVH-26/77" and facts["discharge_date"] == "2026-06-17"


def test_a_rate_in_the_side_panel_is_no_charge():
    rows = page([(0, "Particulars", 90), (300, "Amount", 400)], [(0, "Nursing", 90), (350, "4,000.00", 400)])
    panel = dict(text="Rate per day Rs. 9,500.00", y=99, h=20, cells=[], panel=True)
    assert len(parse([*rows, panel], 0)["lines"]) == 1
    assert len(parse([*rows, panel | dict(panel=False)], 0)["lines"]) == 2


def test_an_ordinary_heading_is_no_side_panel():
    plain = page([(0, "Patient", 60), (200, "Example Person", 400)], [(0, "Policy", 60), (200, "S-123", 300)])
    assert readings.side_panel(plain) is None
