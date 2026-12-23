"""Faults an independent judge found on 23 December, each worked out by hand first."""

import io
import re

import pytest
from PIL import Image

from app import vision
from app.combine import combine
from app.rules import MIXED_ROOMS, adjudicate
from app.vocabulary import ACCIDENT, expense
from scripts.sample_policy import policy
from tests.test_rules import MEMBER, documents


@pytest.mark.parametrize(
    "name",
    [
        "Implant (OT)",
        "Knee implant - TKR surgery",
        "Blood test before surgery",
        "X-ray in OT",
        "Pre-surgery investigations",
        "Laboratory - OT",
        "Operation theatre implants",
    ],
)
def test_goods_and_tests_are_not_cut_with_the_room(name):
    assert expense(name) == "covered"


@pytest.mark.parametrize(
    "name",
    [
        "Surgeon fee for implant",
        "Implant surgery charges",
        "OT charges for implant",
        "OT charges",
        "Implant and surgery charges",
        "Implant/surgery",
        "Surgery with implant",
    ],
)
def test_the_work_itself_still_is(name):
    assert expense(name) == "linked"


def test_a_bone_broken_by_disease_is_no_accident():
    assert not re.search(ACCIDENT, "pathological fracture of femur due to metastasis", re.I)
    assert re.search(ACCIDENT, "fracture of femur", re.I)


PAGE = io.BytesIO()
Image.new("RGB", (50, 80)).save(PAGE, "JPEG")


@pytest.mark.parametrize(
    "again, kept",
    [
        (([11600, 900], 12500), 0),  # still wrong
        (([11800, 900], 12700), 1),  # adds up to the total seen before
        (([11600, 900], 12700), 0),
        (([1600, 900], 2500), 0),  # adds up, but to another total
    ],
)
def test_a_handwritten_bill_that_does_not_add_up_is_read_again_in_parts(monkeypatch, again, kept):
    def bill(amounts, total):
        lines = [dict(label="Nursing", amount=amount) for amount in amounts]
        return dict(kind="bill", lines=lines, total=total)

    replies = [{"copy": ["x"]}, bill([11600, 900], 12700), {"copy": ["x"]}, bill(*again)]
    pictures = []

    def ask(guide, examples, question, shape, **limits):
        pictures.append(str(question).count("image_url") // 2)
        return replies[len(pictures) - 1]

    monkeypatch.setattr(vision, "ask", ask)
    answer = vision.look(PAGE.getvalue(), by_hand=True)
    assert answer == replies[3 if kept else 1] | dict(by_hand=True)
    assert len(pictures) == 4 and pictures[2] > pictures[0]


def settle(rows, room="", procedure="", diagnosis="Pneumonia", days=(15, 17), **member):
    member = MEMBER | {"DateOfBirth": "1980-01-10"} | member
    stay = "Admitted: 2026-06-{}\nDischarged: 2026-06-{}\n".format(*days)
    total = sum(amount for _, amount in rows)
    lines = "\n".join(f"{name} {amount:,}.00" for name, amount in rows)
    bill = f"FINAL BILL\nBill No: Q7\nPatient: Example Person\n{stay}{room}"
    bill += f"\nParticulars Amount\n{lines}\nTOTAL {total:,}.00"
    summary = (
        f"DISCHARGE SUMMARY\nName: Example Person\nDiagnosis: {diagnosis}\n{procedure}\n{stay}"
    )
    data = combine(documents(bill, summary), member, {})
    result, trace = adjudicate(data, member, policy(member["Plan"]))
    return result["decision"], result["payable_amount"], trace


SINGLE = "Room: Single @ Rs 10,000/day x 2"  # twice the limit


def test_each_of_several_rooms_is_held_to_its_own_limit():
    rows = [("ICU charges 2 days", 20000), ("Room rent 3 days", 27000)]
    rows += [("Nursing charges", 9000), ("Pharmacy", 40000)]
    decision, payable, trace = settle(rows, days=(15, 20), Plan="FAMILY")
    assert (decision, payable) == ("query", 20000 + 3 * 6000 + 9000 + 40000)
    assert MIXED_ROOMS in trace["issues"]


def test_tax_on_the_room_is_no_second_room():
    rows = [("Room rent", 20000), ("Nursing", 4000), ("Pharmacy", 5000), ("GST on room", 1000)]
    decision, payable, trace = settle(rows, SINGLE)
    assert (decision, payable) == ("query", 10000 + 2000 + 5000)
    assert "Unmapped item: GST on room" in trace["issues"]


def test_an_implant_used_in_the_theatre_is_paid_in_full():
    rows = [("Room rent", 20000), ("Surgeon fees", 40000), ("Implant (OT)", 80000)]
    assert settle(rows, SINGLE)[:2] == ("partial", 10000 + 20000 + 80000)


def test_one_named_eye_is_shown_with_one_cap_and_still_checked():
    rows = [("Room rent", 4000), ("Surgeon fees", 50000), ("Intraocular lens", 30000)]
    eyes = dict(diagnosis="Bilateral cataract", procedure="Procedure: Phaco with IOL right eye")
    assert settle(rows, days=(15, 16), **eyes)[:2] == ("query", 40000)


@pytest.mark.parametrize("born, asks", [("1950-01-01", True), ("1980-01-10", False)])
def test_an_officer_chooses_the_order_of_ceiling_and_co_pay(born, asks):
    rows = [("Surgeon fees", 150000), ("Implants", 60000)]
    member = dict(SumInsured="200000", DateOfBirth=born, days=(15, 20))
    decision, payable, trace = settle(rows, **member)
    assert (decision, payable) == (("query", 180000) if asks else ("partial", 200000))
    choice = "pays ₹1,80,000, the amount shown. Co-pay first (§1.3) pays ₹1,89,000, ₹9,000 more"
    assert any(choice in issue for issue in trace["issues"]) == asks


def test_a_bone_broken_by_disease_in_the_first_month_is_checked_before_it_is_refused():
    ill = dict(diagnosis="Pathological fracture of femur", FirstPolicyStartDate="2026-06-10")
    decision, payable, trace = settle([("Surgeon fees", 50000)], **ill)
    assert (decision, payable) == ("query", 0)
    assert any("clause 3.1" in issue for issue in trace["issues"])
