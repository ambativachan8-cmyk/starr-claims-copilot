"""Faults an independent judge found on 23 December, each worked out by hand first."""

import io
import re

import pytest
from PIL import Image

from app import vision
from app.vocabulary import ACCIDENT, expense


@pytest.mark.parametrize(
    "name",
    ["Implant (OT)", "Knee implant - TKR surgery", "Blood test before surgery", "X-ray in OT"],
)
def test_goods_and_tests_are_not_cut_with_the_room(name):
    assert expense(name) == "covered"


@pytest.mark.parametrize(
    "name",
    ["Surgeon fee for implant", "Implant surgery charges", "OT charges for implant", "OT charges"],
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
