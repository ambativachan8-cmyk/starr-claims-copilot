"""Rules that meet in one claim, checked by hand and against a second plain calculator."""

import random
from datetime import date, timedelta

import pymupdf
import pytest

from app.combine import combine
from app.policy import terms, wording
from app.rules import adjudicate
from scripts.sample_policy import clause_texts, policy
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
    room, icu, per_eye, *_ = PLANS[claim["plan"]]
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
    percent = sum(p for p, first, last in claim["tiers"] if first <= age <= last)
    payable = half_up(capped, 100 - percent, 100)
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
    *_, percent, from_age = PLANS[plan]
    tiers = [(percent, from_age, 150)]
    if rng.random() < 0.5:  # a revised clause with one, two or three tiers by age
        ages = sorted(rng.sample(range(58, 64), 3)) + [150]
        tiers = [
            (rng.randint(1, 100), first, following - rng.choice([1, 1, 2]))
            for first, following in zip(ages, ages[1:])
        ][: rng.randint(1, 3)]
        tiers = [tier for tier in tiers if tier[1] <= tier[2]] or [(5, 61, 150)]
    return dict(
        tiers=tiers, plan=plan, insured=insured, icu=icu, rate=rate, nights=nights, at=at, born=born,
        start=min(start, at), eyes=rng.choice([0, 0, 1, 2]), rows=rows,
    )


def as_clause(tiers):
    """The tiers in one of several wordings, picked by their own numbers."""
    parts = []
    for percent, first, last in tiers:
        who = [f"aged {first} to {last}", f"aged {first} or above and below {last + 1}",
               f"aged {first} years or more but under {last + 1} years"][percent % 3]
        parts.append(f"{percent}% co-pay for persons {who}")
    return ", and ".join(parts) + ", after all other deductions and sub-limits."


def by_desk(claim):
    usual = claim["tiers"] == [(*PLANS[claim["plan"]][3:], 150)]
    told = {0: "Dengue fever", 1: "Cataract\nProcedure: Phaco right eye",
            2: "Cataract\nProcedure: Phaco both eyes"}[claim["eyes"]]
    return settle(
        claim["rows"],
        f"Room: {'ICU' if claim['icu'] else 'Single'} @ Rs {claim['rate']:,}/day x {claim['nights']}",
        (str(claim["at"]), str(claim["at"] + timedelta(claim["nights"]))),
        told,
        {} if usual else {"6.1": as_clause(claim["tiers"])},
        Plan=claim["plan"],
        SumInsured=str(claim["insured"]),
        DateOfBirth=str(claim["born"]),
        FirstPolicyStartDate=str(claim["start"]),
    )


def test_two_calculators_agree_on_made_up_claims(count=700, seed=2026):
    rng, seen = random.Random(seed), set()
    for _ in range(count):
        claim = made_up(rng)
        result, trace = by_desk(claim)
        assert not result["fraud_flags"], claim
        decision, payable = by_hand(claim)
        if {"1.3", "6.1"} <= {step["code"] for step in trace["steps"]}:
            decision = "query"  # an officer chooses which comes first
        assert (decision == "query") == bool(trace["issues"]), (claim, trace["issues"])
        assert (result["decision"], result["payable_amount"]) == (decision, payable), claim
        lines = [line["payable"] for line in trace["lines"]]
        assert sum(lines) == result["payable_amount"] and min(lines) >= 0
        seen |= {step["code"] for step in trace["steps"]} | {result["decision"]}
    # Every rule took part, so agreement means something.
    assert seen == {"4.3", "1.3", "6.1", "approve", "partial", "reject", "query"}


# How the policy may say it. Ages are completed years at admission.
TWENTY_FROM_70 = [
    "A co-payment of 20% applies only from age 70.",
    "20% co-pay for persons aged seventy or above.",
    "A co-payment of twenty per cent applies to insured persons aged 70 years or more.",
    "Co-payment of 20 percent applies when the insured is over 69 years of age.",
    "A 20% co-payment shall apply when the insured person is aged seventy (70) or above on "
    "the date of admission, after all other deductions and sub-limits.",
    "Members who have completed 70 years of age pay a co-payment of 20%.",
    "When the insured person is aged 70 or above, a co-payment of 20% applies.",
    "Patients aged 70 or above bear a 20% co-payment.",
    "0% co-payment for persons aged up to the age of 69 and 20% from the age of 70.",
]
BANDS = [
    "A co-payment of 10% applies when the insured is aged 61 or above and below 70.",
    "10% co-pay for persons aged 61 to 69.",
    "Co-payment of ten per cent is payable by members aged 61 years or above but under 70.",
]
TIERS = [
    "A co-payment of 10% applies when the insured is aged 61 to 69 and 20% when aged 70 or above.",
    "10% co-pay for persons aged 61 or above and below 70, and 20% co-pay for persons aged 70 "
    "or above, after all other deductions and sub-limits.",
    "A co-payment of 10% applies for ages 61 to 69 and 20% for ages 70 and above.",
    "A co-payment of 10% applies from age 61 to 69. A co-payment of 20% applies from age 70.",
]
EVERYONE = [
    "A 10% co-payment applies to all claims.",
    "Co-payment of ten percent is applicable on each admissible claim irrespective of age, "
    "after all other deductions and sub-limits.",
]


def share_paid(clause, age):
    born = f"{2026 - age}-06-15"  # a birthday on the day of admission
    return outcome([("Pharmacy", 10000)], wording={"6.1": clause}, DateOfBirth=born)


@pytest.mark.parametrize(
    "clauses, payable",
    [
        (["No co-payment is applicable."], {30: 10000, 80: 10000}),
        (TWENTY_FROM_70, {60: 10000, 69: 10000, 70: 8000, 90: 8000}),
        (BANDS, {60: 10000, 61: 9000, 69: 9000, 70: 10000}),
        (TIERS, {60: 10000, 61: 9000, 69: 9000, 70: 8000}),
        (EVERYONE, {5: 9000, 80: 9000}),
    ],
)
def test_a_co_pay_in_other_plain_words_is_followed(clauses, payable):
    for clause in clauses:
        for age, rupees in payable.items():
            decision = "approve" if rupees == 10000 else "partial"
            assert share_paid(clause, age) == (decision, rupees), (clause, age)


@pytest.mark.parametrize(
    "clause",
    [
        # Which one applies at 75, or do both?
        "10% when aged 61 or above and 20% when aged 70 or above co-payment applies.",
        "A co-payment of 10% applies when the insured is aged 61 or above and 20% when aged 70 "
        "or above.",
        "A co-payment of 10% applies to every claim and 20% when aged 70 or above.",
        "10% co-pay for persons aged 61 to 70 and 20% co-pay for persons aged 70 or above.",
        "A co-payment of 10% applies when the insured is aged between 61 and 70.",
        "20% co-pay for persons aged 70 or above, up to INR 5,000.",
        "20% co-pay for persons aged 70 or above, except accidents.",
        "20% co-pay for persons aged 70 or above in a non-network hospital.",
        "20% co-pay for planned admissions of persons aged 70 or above.",
        "20% co-pay for persons aged 70 or above at entry.",
        "20% co-pay for persons not aged 70 or above.",
        "20% co-pay unless the insured is aged 70 or above.",
        "20% co-pay for persons aged 70 or below 61.",
        "20% co-pay for persons aged 70 or above and below 61.",
        # On a family policy these speak of the others too.
        "A co-payment of 20% applies when all insured persons are aged 70 or above.",
        "A co-payment of 20% applies if an insured person is aged 70 or above.",
        "20% co-pay where the eldest insured is aged 70 or above.",
        "20% co-pay for persons aged seventy (75) or above.",
        "A co-payment of 20% (ten per cent) applies to every claim.",
        "A co-payment of 120% applies to every claim.",
        "A co-payment of 20% applies from 1 April 2027.",
        "A co-payment of 20% applies to every second claim.",
        "A deductible of 20% applies to every claim.",
        "20% applies to every claim.",
        "A co-payment of 10% applies to every claim. The company may waive it.",
        "A co-payment of INR 20 applies to every claim.",
        "",
    ],
)
def test_a_co_pay_with_a_condition_or_two_answers_reaches_an_officer(clause):
    for age in (50, 65, 75):
        assert share_paid(clause, age)[0] == "query", age


@pytest.mark.parametrize(
    "rows, told, insured, settled",
    [
        ([("Pharmacy", 60000)], "Cataract right eye", 500000, "partial"),
        # "Other deductions" may or may not include the sum insured, so this one is asked.
        ([("Pharmacy", 60000)], "Flu", 50000, "query"),
    ],
)
def test_a_co_pay_that_does_not_say_it_comes_last_stops_only_at_a_cap(
    rows, told, insured, settled
):
    """10% off 60,000 and then the cap pays more than the cap and then 10% off."""
    silent = {"6.1": "A co-payment of 10% applies to every claim."}
    last = {"6.1": "A co-payment of 10% applies to every claim, after all other deductions."}
    member = dict(told=told, SumInsured=str(insured))
    assert outcome(rows, wording=silent, **member)[0] == "query"
    assert outcome(rows, wording=last, **member)[0] == settled
    assert outcome([("Pharmacy", 1000)], wording=silent, **member) == ("partial", 900)


ROOM = [
    "Room rent is limited to Rs 4,000 a day for a normal room and Rs. 9,000 a day for ICU.",
    "Room rent is payable up to four thousand rupees per day for a normal room and up to nine "
    "thousand rupees per day for an ICU.",
    "Room rent is covered up to ₹4,000 per day for a normal room and 1.8% of the sum insured "
    "per day for intensive care.",
    "Room rent is payable up to INR 9,000 per day for ICU and INR 4,000 per day for a normal "
    "room.",
]


@pytest.mark.parametrize("clause", ROOM)
def test_a_room_limit_in_other_plain_words_is_followed(clause):
    rows, wording = [("Room rent", 20000)], {"4.1": clause}
    single, icu = (f"Room: {kind} @ Rs 10,000/day x 2" for kind in ("Single", "ICU"))
    assert outcome(rows, single, wording=wording, **YOUNG) == ("partial", 8000)
    assert outcome(rows, icu, wording=wording, **YOUNG) == ("partial", 18000)


@pytest.mark.parametrize(
    "clause",
    [
        "Room rent is payable up to 1% of the sum insured or INR 4,000 per day, whichever is "
        "lower, for a normal room and INR 9,000 per day for ICU.",
        "Room rent is payable up to INR 4,000 per day for a normal room.",
        "Room rent is payable up to INR 4,000 per day for a normal room and INR 9,000 per day "
        "for ICU, for the first 7 days.",
        "Room rent is payable up to INR 4,000 per stay for a normal room and INR 9,000 per "
        "stay for ICU.",
        "Room rent is payable up to 1.2.3% of the sum insured per day for a normal room and "
        "INR , per day for ICU.",
    ],
)
def test_a_room_limit_with_a_condition_reaches_an_officer(clause):
    rows = [("Room rent", 6000)]
    room = "Room: Single @ Rs 3,000/day x 2"
    assert outcome(rows, room, wording={"4.1": clause}, **YOUNG)[0] == "query"


def test_a_cataract_limit_in_other_plain_words_is_followed():
    eye = dict(told="Cataract right eye", **YOUNG)
    for clause in (
        "Cataract surgery is payable up to Rs 25,000 for each eye, inclusive of all charges, "
        "after other deductions.",
        "Cataract surgery is limited to twenty-five thousand rupees per eye, including all "
        "charges, after other deductions.",
    ):
        found = outcome([("Pharmacy", 60000)], wording={"4.3": clause}, **eye)
        assert found == ("partial", 25000), clause
    for clause in (
        "Cataract surgery is paid up to INR 25,000 per eye.",
        "Cataract surgery is paid up to INR 25,000, inclusive of all charges, after other "
        "deductions.",
        "Cataract surgery is paid up to INR 25,000 per eye, inclusive of all charges except the "
        "lens, after other deductions.",
    ):
        assert outcome([("Pharmacy", 60000)], wording={"4.3": clause}, **eye)[0] == "query"


FIRST_45_DAYS = [
    "Any illness contracted within the first forty-five days of the first policy start date is "
    "not covered. This does not apply to accidents.",
    "Expenses for any illness contracted during the first 45 days from the first policy start "
    "date are not payable, except for accidents.",
]
AFTER_36_MONTHS = [
    "Cataract, knee replacement and kidney stones are covered only after three years of "
    "continuous cover from the first policy start date.",
    "Treatment for cataract, knee replacement and kidney stones is not payable until "
    "thirty-six months of continuous coverage from the start date of the first policy.",
]


@pytest.mark.parametrize("clause", FIRST_45_DAYS)
def test_the_first_wait_in_other_plain_words_is_followed(clause):
    for start, decision in (("2026-05-01", "approve"), ("2026-05-02", "reject")):
        found = outcome([("Pharmacy", 100)], wording={"3.1": clause},
                        **YOUNG | dict(FirstPolicyStartDate=start))
        assert found[0] == decision, start


@pytest.mark.parametrize("clause", AFTER_36_MONTHS)
def test_the_long_wait_in_other_plain_words_is_followed(clause):
    for start, decision in (("2023-06-15", "approve"), ("2023-06-16", "reject")):
        found = outcome([("Pharmacy", 100)], told="Kidney stones", wording={"3.2": clause},
                        **YOUNG | dict(FirstPolicyStartDate=start))
        assert found[0] == decision, start


@pytest.mark.parametrize(
    "code, clause",
    [
        ("3.1", "Expenses for any illness contracted within 30 days of the policy start date are "
         "not payable. This does not apply to accidents."),  # a renewal starts one too
        ("3.1", "Expenses for any illness contracted within 30 days of the first policy start "
         "date are not payable."),
        ("3.1", "Expenses for any illness contracted within 30 days of the first policy start "
         "date are not payable. This does not apply to accidents or renewals."),
        ("3.2", "Treatment of cataract in persons below sixty, inguinal hernia, knee "
         "replacement, hysterectomy and kidney stones is payable only after 24 months of "
         "continuous coverage from the first policy start date."),
        ("3.2", "Treatment of cataract and related complications is payable only after 24 "
         "months of continuous coverage from the first policy start date."),
        # The word list knows "cataract", and would look for "cataract surgery" to the letter.
        ("3.2", "Treatment of cataract surgery, inguinal hernia, knee replacement, hysterectomy "
         "and kidney stones is payable only after 24 months of continuous coverage from the "
         "first policy start date."),
        ("3.2", "Treatment of cataract is payable only after 24 months from the first policy "
         "start date."),
        ("7.5", "A deductible of INR 1,000 applies to every claim."),
        ("7.5", "Claims sent after 30 days are not paid."),
        ("7.2", "The company may reduce the amount payable by 5% for late papers."),
    ],
)
def test_other_conditions_in_a_wait_or_a_new_clause_reach_an_officer(code, clause):
    new = YOUNG | dict(FirstPolicyStartDate="2025-06-01")
    rows = [("Pharmacy", 10000)]
    assert outcome(rows, told="Cataract right eye", wording={code: clause}, **new)[0] != "approve"
    assert outcome(rows, wording={code: clause}, **new)[0] == "query"


HEADINGS = "Definitions,Coverage,Waiting periods,Limits,Exclusions,Cost sharing,Claims".split(",")
TITLE = "Starr Smart Health: Policy Wording\n"


def printed(folder, change=lambda text: text):
    """The sample policy as a PDF. A form feed starts a new page."""
    clauses, text = clause_texts("SMART"), TITLE
    for number, heading in enumerate(HEADINGS, 1):
        text += f"{number}. {heading}\n"
        text += "".join(f"{c} {t}\n" for c, t in clauses.items() if c[0] == str(number))
    with pymupdf.open() as pdf:
        for page in change(text).split("\f"):
            pdf.new_page().insert_textbox((40, 40, 560, 800), page, fontsize=9)
        pdf.save(folder / "smart_policy_wording.pdf")
    return wording(str(folder), "SMART")


def test_the_printed_policy_is_read_across_pages(tmp_path):
    whole = printed(tmp_path)
    assert whole["unfamiliar"] == [] and whole["terms"] == policy()["terms"]
    (tmp_path / "two").mkdir()
    # A page may start with the title again, and a sentence may run over the page.
    two = printed(tmp_path / "two", lambda t: t.replace("5. Exc", f"\f{TITLE}5. Exc")
                  .replace("61 or above at", "61 or above\fat"))
    assert two["unfamiliar"] == [] and two["terms"] == whole["terms"]
    assert [two["clauses"][c]["page"] for c in ("4.3", "5.1", "6.1", "7.2")] == [1, 2, 2, 3]


@pytest.mark.parametrize(
    "old, new, code",
    [
        ("7. Claims", "\fThis applies only outside the network.\n7. Claims", "6.1"),
        ("6. Cost sharing", "6. Cost sharing. All co-payments stop at INR 5,000.", "5.2"),
        ("7.4 Claims", "6.1 No co-payment applies.\n7.4 Claims", "6.1"),
        ("7.4 Claims", "7.4 Notwithstanding 6.1 no co-payment applies to women.\n7.5 Claims", "6.1"),
        ("7.4 Claims", "8. Endorsement. The co-payment is waived for women.\n7.4 Claims", "7.2"),
        ("limits in Section 4.", "limits in Section 4. Maternity is covered.", "2.1"),
    ],
)
def test_no_sentence_of_the_policy_is_dropped(tmp_path, old, new, code):
    found = printed(tmp_path, lambda text: text.replace(old, new))
    assert code in found["unfamiliar"], found["clauses"]


# Any of these words, anywhere in a sentence we follow, changes what it means.
TWISTS = ["not", "except", "unless", "network", "planned", "up to inr 500", "in kerala", "half",
          "outside india", "or", "if approved", "whichever is lower", "for women", "7"]
FOLLOWED = [("6.1", clause) for clause in [*TWENTY_FROM_70, *BANDS, *TIERS, *EVERYONE]]
FOLLOWED += [("4.1", clause) for clause in ROOM]
FOLLOWED += [("3.1", clause) for clause in FIRST_45_DAYS]
FOLLOWED += [("3.2", clause) for clause in AFTER_36_MONTHS]


@pytest.mark.parametrize("code, clause", FOLLOWED)
def test_one_more_word_anywhere_stops_the_clause(code, clause):
    assert code not in terms({code: dict(text=clause)})[1]
    words = clause.split()
    for place in range(len(words) + 1):
        for twist in TWISTS:
            text = " ".join([*words[:place], twist, *words[place:]])
            assert code in terms({code: dict(text=text)})[1], text
