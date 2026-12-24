"""Faults found while exams 5b and 10 ran: a lens operation nobody calls a cataract, and an ICD
code after a slash. Amounts and dates are worked out by hand.

The lens bill is ₹70,000. FAMILY pays at most ₹35,000 for one eye, after 24 months."""

import pytest

from app.extract import read_value
from tests.test_new_rules import claim, papers

LENS = "Surgeon fees 1 40,000.00 40,000.00\nImplant lens 1 25,000.00 25,000.00\nPharmacy 5,000.00\n"
NO_LENS = "Surgeon fees 1 65,000.00 65,000.00\nPharmacy 5,000.00\n"
WAIT = "Check clause 3.2: a lens operation is usually for a cataract"
LIMIT = "Check clause 4.3: a cataract operation is paid up to ₹35,000 per eye"
UNNAMED = [
    "Diagnosis: Senile lens opacity\nProcedure: Lens extraction with IOL",
    "Diagnosis: Diminished vision right eye\nProcedure: Lens removal right eye",
    "Diagnosis: Clouding of the lens\nProcedure: Intraocular lens implantation",
    "Diagnosis: Lenticular opacity\nProcedure: ECCE",
    "Diagnosis: Blurred vision\nProcedure: Eye surgery\nCourse: Removal of the lens was uneventful",
]


def lens_claim(treatment, since, lines=NO_LENS):
    docs = papers("2026-09-05", "2026-09-07", treatment, lines)
    result, trace = claim(docs, FirstPolicyStartDate=since)
    return result["decision"], result["payable_amount"], [p for p in trace["issues"] if "lens" in p
                                                         or "cataract" in p]


@pytest.mark.parametrize("treatment", UNNAMED)
def test_a_lens_operation_not_called_a_cataract_is_never_paid_without_an_officer(treatment):
    decision, _, points = lens_claim(treatment, "2026-06-01")
    assert decision == "query" and WAIT in points
    decision, _, points = lens_claim(treatment, "2019-06-01")
    assert decision == "query" and points == [LIMIT]


def test_the_bill_alone_can_show_the_lens():
    treatment = "Diagnosis: Blurred vision\nProcedure: Eye surgery"
    assert lens_claim(treatment, "2019-06-01", LENS)[0] == "query"
    assert lens_claim(treatment, "2019-06-01")[0] == "approve"


def test_a_lens_row_on_the_bill_of_a_knee_operation_means_nothing():
    treatment = "Diagnosis: Medial meniscus tear, left knee\nProcedure: Arthroscopic repair"
    lines = "Surgeon fees 1 40,000.00 40,000.00\nImplants and lenses 1 30,000.00 30,000.00\n"
    assert lens_claim(treatment, "2019-06-01", lines) == ("approve", 70000, [])
    assert lens_claim(treatment, "2026-06-01", lines) == ("approve", 70000, [])


def test_a_named_cataract_is_still_settled():
    treatment = "Diagnosis: Cataract right eye\nProcedure: Phaco with IOL right eye"
    assert lens_claim(treatment, "2019-06-01", LENS) == ("partial", 35000, [])
    assert lens_claim(treatment, "2026-06-01", LENS) == ("reject", 0, [])


@pytest.mark.parametrize(
    "treatment",
    [
        "Diagnosis: Pneumonia\nPast history: IOL implantation in 2015",
        "Diagnosis: Dengue fever\nCourse: No lens opacity seen",
        "Diagnosis: Corneal ulcer\nProcedure: Corneal repair",
    ],
)
def test_an_old_or_absent_lens_operation_holds_nothing_up(treatment):
    assert lens_claim(treatment, "2019-06-01") == ("approve", 70000, [])
    assert lens_claim(treatment, "2026-06-01") == ("approve", 70000, [])


def test_a_lens_operation_below_the_limit_is_paid_after_the_wait():
    lines = "Surgeon fees 1 20,000.00 20,000.00\nPharmacy 5,000.00\n"
    assert lens_claim(UNNAMED[0], "2019-06-01", lines) == ("approve", 25000, [])


@pytest.mark.parametrize(
    "printed, words",
    [
        ("Pneumonia / J18.9", "Pneumonia"),
        ("Typhoid fever / AQ1.0", "Typhoid fever"),
        ("Dengue fever / A90", "Dengue fever"),
        ("Fracture of vertebrae D11 / D12", "Fracture of vertebrae D11 / D12"),
        ("Disc prolapse L4/L5", "Disc prolapse L4/L5"),
        ("Cholecystitis / gallstones", "Cholecystitis / gallstones"),
    ],
)
def test_an_icd_code_after_a_slash_is_not_part_of_the_diagnosis(printed, words):
    assert read_value("diagnosis", printed) == words
