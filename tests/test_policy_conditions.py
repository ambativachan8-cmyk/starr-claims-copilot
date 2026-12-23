"""Rules that meet in one claim, checked by hand and against a second plain calculator."""

import random
from datetime import date, timedelta

import pytest

from app.extract import combine
from app.rules import adjudicate
from scripts.sample_policy import policy
from tests.test_rules import MEMBER, documents

YOUNG = dict(DateOfBirth="1980-01-01")


def settle(rows, room="", stay=("2026-06-15", "2026-06-17"), told="Pneumonia", wording=(),
           reading=None, **changes):
    """Decide a claim from (expense, rupees) rows. Return the result and the trace."""
    member = MEMBER | changes
    lines = "\n".join(f"{name} {amount:,}.00" for name, amount in rows)
    bill = (
        f"FINAL BILL\nBill No: Z9\nPatient: Example Person\nAdmitted: {stay[0]}\n"
        f"Discharged: {stay[1]}\n{room}\nParticulars Amount\n{lines}\n"
        f"TOTAL {sum(amount for _, amount in rows):,}.00"
    )
    summary = (
        f"DISCHARGE SUMMARY\nName: Example Person\nDate of admission: {stay[0]}\n"
        f"Date of discharge: {stay[1]}\nDiagnosis: {told}"
    )
    data = combine(documents(bill, summary), member, {})
    return adjudicate(data, member, policy(member["Plan"], wording), reading)


def outcome(*args, **changes):
    result, _ = settle(*args, **changes)
    return result["decision"], result["payable_amount"]


@pytest.mark.parametrize(
    "admitted, left, payable",
    # Born on 29 Feb 1964. In 2025 that birthday falls on 1 March, so 28 Feb is still 60.
    [("2025-02-28", "2025-03-02", 10000), ("2025-03-01", "2025-03-03", 9000)],
)
def test_a_leap_day_birthday_comes_on_the_first_of_march(admitted, left, payable):
    member = dict(DateOfBirth="1964-02-29", FirstPolicyStartDate="2020-01-01")
    assert outcome([("Pharmacy", 10000)], stay=(admitted, left), **member)[1] == payable


@pytest.mark.parametrize(
    "admitted, left, decision",
    # Cover began on 29 Feb 2024. The 24th month still includes 28 Feb 2026.
    [("2026-02-28", "2026-03-02", "reject"), ("2026-03-01", "2026-03-03", "approve")],
)
def test_twenty_four_months_from_a_leap_day_are_not_cut_short(admitted, left, decision):
    member = YOUNG | dict(FirstPolicyStartDate="2024-02-29")
    found = outcome([("Pharmacy", 10000)], stay=(admitted, left), told="Kidney stones", **member)
    assert found[0] == decision


@pytest.mark.parametrize(
    "rows, room, decision",
    [
        # Two nights. Three calendar days are a fair count, and five are not.
        ([("Room rent", 15000)], "Room: Single @ Rs 5,000/day x 3", "approve"),
        ([("Room rent", 25000)], "Room: Single @ Rs 5,000/day x 5", "query"),
        ([("Room rent 5 days", 25000)], "", "query"),
        # Three rows for two nights are three days at 5,000, not two at 7,500.
        ([("Room rent", 5000)] * 3, "", "query"),
        # One "unit" of ₹20,000 is not a room of ₹20,000 a day.
        ([("Room rent 1 20,000.00", 20000)], "", "query"),
        ([("ICU 2 days", 20000), ("Ward bed 1 days", 5000)], "", "approve"),
    ],
)
def test_more_room_days_than_the_stay_are_not_paid_unseen(rows, room, decision):
    assert outcome([*rows, ("Pharmacy", 5000)], room, **YOUNG)[0] == decision


def test_a_rent_that_does_not_divide_still_gives_the_exact_share():
    # 5,000 × 3 days ÷ 20,000 is 75%. Nursing 4,002 at 75% is 3,001.50, so 3,002.
    rows = [("Room rent 3 days", 20000), ("Nursing charges", 4002)]
    three = ("2026-06-15", "2026-06-18")
    assert outcome(rows, stay=three, **YOUNG)[1] == 18002


def test_cataract_beside_another_illness_does_not_cap_the_other_illness():
    rows, both = [("Pharmacy", 60000)], "Pneumonia, cataract right eye"
    other = dict(state="", readings=[], care={})  # the model names no listed treatment
    assert outcome(rows, told=both, reading=other, **YOUNG)[0] == "query"
    knee = "Cataract right eye\nProcedure: Hernia repair"
    assert outcome(rows, told=knee, **YOUNG)[0] == "query"
    lens = "Cataract right eye\nProcedure: IOL implantation"
    assert outcome(rows, told=lens, **YOUNG) == ("partial", 40000)
    assert outcome([("Pharmacy", 30000)], told=both, reading=other, **YOUNG)[0] == "approve"


def test_an_accident_years_ago_does_not_cover_an_illness_in_the_first_month():
    new = YOUNG | dict(FirstPolicyStartDate="2026-06-05")
    rows = [("Pharmacy", 60000)]
    old = "Pneumonia\nPast history: fracture femur in 2010"
    assert outcome(rows, told=old, **new)[0] == "query"
    now = "Head injury\nBrought after a road traffic accident"
    assert outcome(rows, told=now, **new) == ("approve", 60000)
    fell = "Subdural haematoma\nHistory of fall from stairs today"
    assert outcome(rows, told=fell, **new)[0] != "reject"


# A second calculator. It shares no code with app/rules.py: whole rupees, no fractions, and
# the calendar as (year, month, day).
PLANS = {  # normal room, ICU, cataract per eye, co-pay per cent, from age
    "SMART": (None, None, 40000, 10, 61),
    "FAMILY": (6000, 12000, 35000, 0, 0),
    "SENIOR": (5000, 10000, 30000, 20, 0),
}
NOT_COVERED = {"Gloves", "Toiletries", "Attendant charges", "Telephone charges"}
SHARED = {"Nursing charges", "Doctor visit charges", "Surgeon fees", "OT charges"}
FULL = {"Pharmacy", "Diagnostics", "Implants", "Consumables"}


def half_up(amount, times, over):
    return (2 * amount * times + over) // (2 * over)


def by_hand(claim):
    room, icu, per_eye, percent, from_age = PLANS[claim["plan"]]
    insured, at, born, start = (claim[key] for key in ("insured", "at", "born", "start"))
    limit = (icu or insured // 50) if claim["icu"] else (room or insured // 100)
    age = at.year - born.year - ((at.month, at.day) < (born.month, born.day))
    months = (at.year - start.year) * 12 + at.month - start.month - (at.day < start.day)
    if at.toordinal() - start.toordinal() < 30 or claim["eyes"] and months < 24:
        return "reject", 0
    total = lost = cut = 0
    for name, amount in claim["rows"]:
        if name in NOT_COVERED:
            lost += amount
            continue
        paid = amount
        if (name in SHARED or name == "Room rent") and claim["rate"] > limit:
            paid = half_up(amount, limit, claim["rate"])
        cut += amount - paid
        total += paid
    capped = min(total, per_eye * claim["eyes"] if claim["eyes"] else total, insured)
    share = 100 - percent if age >= from_age else 100
    payable = half_up(capped, share, 100)
    if not payable:
        return "reject", 0
    billed = sum(amount for _, amount in claim["rows"])
    small = payable == billed - lost and lost * 20 <= billed
    return ("approve" if small else "partial"), payable


def made_up(rng):
    """A claim that sits on or beside as many limits as possible."""
    plan, insured = rng.choice(list(PLANS)), rng.choice([100000, 300000, 500000, 750000])
    icu, near = rng.random() < 0.3, rng.choice([-1, 0, 0, 1])
    room, ward, *_ = PLANS[plan]
    limit = (ward or insured // 50) if icu else (room or insured // 100)
    rate = rng.choice([limit + near, limit * 2, limit * 3 // 2, rng.randint(1, 30000)])
    nights = rng.randint(1, 9)
    at = date(2026, 1, 1) + timedelta(rng.randrange(1400))
    if rng.random() < 0.1:
        at = rng.choice([date(2026, 2, 28), date(2027, 3, 1), date(2028, 2, 29)])
    age, years = rng.choice([30, 60, 61, 61, 61, 75]), rng.choice([0, 1, 2, 2, 2, 5])

    def before(years, near):
        try:
            return at.replace(year=at.year - years) + timedelta(near)
        except ValueError:
            return at.replace(year=at.year - years, day=28) + timedelta(near)

    born = rng.choice([before(age, near), before(age, rng.randint(-2, 2)), date(1964, 2, 29)])
    start = before(years, rng.choice([-30, -29, -31, -1, 0, 0, 1]))
    top = rng.choice([3, 5000, 90000, 400000])
    others = rng.sample(sorted(NOT_COVERED | SHARED | FULL), rng.randint(1, 8))
    rows = [("Room rent", rate * nights)]
    rows += [(name, rng.randint(1, 500 if name in NOT_COVERED else top)) for name in others]
    return dict(
        plan=plan, insured=insured, icu=icu, rate=rate, nights=nights, at=at, born=born,
        start=min(start, at), eyes=rng.choice([0, 0, 1, 2]), rows=rows,
    )


def by_desk(claim):
    told = {0: "Dengue fever", 1: "Cataract\nProcedure: Phaco right eye",
            2: "Cataract\nProcedure: Phaco both eyes"}[claim["eyes"]]
    return settle(
        claim["rows"],
        f"Room: {'ICU' if claim['icu'] else 'Single'} @ Rs {claim['rate']:,}/day x {claim['nights']}",
        (str(claim["at"]), str(claim["at"] + timedelta(claim["nights"]))),
        told,
        Plan=claim["plan"],
        SumInsured=str(claim["insured"]),
        DateOfBirth=str(claim["born"]),
        FirstPolicyStartDate=str(claim["start"]),
    )


def test_two_calculators_agree_on_made_up_claims(count=1500, seed=2026):
    rng, seen = random.Random(seed), set()
    for _ in range(count):
        claim = made_up(rng)
        result, trace = by_desk(claim)
        assert not trace["issues"] and not result["fraud_flags"], (claim, trace["issues"])
        assert (result["decision"], result["payable_amount"]) == by_hand(claim), claim
        lines = [line["payable"] for line in trace["lines"]]
        assert sum(lines) == result["payable_amount"] and min(lines) >= 0
        seen |= {step["code"] for step in trace["steps"]} | {result["decision"]}
    # Every rule took part, so agreement means something.
    assert seen == {"4.3", "1.3", "6.1", "approve", "partial", "reject"}
