"""Rules for inpatient claims. Round individual room adjustments, then allocate the net in rupees."""

import re
from datetime import date, timedelta
from fractions import Fraction as F

from dateutil.relativedelta import relativedelta

from app.policy import allowance, copay_at
from app.schemas import ClaimResult
from app.vocabulary import (
    ACCIDENT,
    BOTH_EYES,
    CATARACT,
    EXCLUDED_CARE,
    HEDGED,
    ICU,
    PAST,
    STAY_DAYS,
    SUGGESTS_EXCLUDED,
    expense,
    listed_treatments,
    payable_kind,
    treats_listed,
)

# The brief says approve means "pay in full", yet the client's labels approve claims that
# lose up to 1.5% to 5.1 incidentals and mark a 9% loss partial. Between those is a
# business choice. Confirm it with the client, then change this one number.
MINOR_EXCLUSIONS = F(5, 100)
LIMITS = {"4.3": "cataract cap", "1.3": "sum insured", "6.1": "co-pay"}
# A hernia repair in a patient who also has a cataract is not a cataract claim.
EYE_SURGERY = rf"{CATARACT}|\biol\b|\blens\b|\beyes?\b|ocular"
DENIALS = {
    "3.1": "Illness within {illness_days} days of cover starting on {start}",
    "3.2": "This treatment is covered only {listed_months} months after {start}",
    "5.2": "This kind of treatment is excluded",
}


def anniversary(day, **later):
    """The same date some months or years later. 29 February comes round on 1 March in a
    year without one, so nobody turns 61, and no wait ends, a day early."""
    then = day + relativedelta(**later)
    return then if then.day == day.day else then + timedelta(days=1)


def eligibility(fields, clinical, member, terms, narrative=""):
    """Return the clause that denies the whole claim, if any, and age at admission."""
    if not member or not fields["admission_date"]:
        return None, None
    at = date.fromisoformat(fields["admission_date"])
    born = date.fromisoformat(member["DateOfBirth"])
    age = at.year - born.year
    age -= at < anniversary(born, years=age)
    if not fields["diagnosis"]:
        return None, age  # the co-pay still applies
    start = date.fromisoformat(member["FirstPolicyStartDate"])
    given = re.sub(r"\b(?:no|not|denies)\b[^.·]*", "", clinical, flags=re.I)
    if re.search(EXCLUDED_CARE, given, re.I):
        return "5.2", age
    # "No history of accident" is not evidence of one.
    positive = re.sub(r"\bno\b[^.·]*", "", f"{clinical} . {narrative}", flags=re.I)
    new = at < start + relativedelta(days=terms.get("illness_days", 0))
    if new and not re.search(ACCIDENT, positive, re.I):
        return "3.1", age
    if at < wait_ends(member, terms) and listed_treatments(clinical, terms):
        return "3.2", age
    return None, age


def wait_ends(member, terms):
    """The day from which the treatments listed in clause 3.2 are covered."""
    start = date.fromisoformat(member["FirstPolicyStartDate"])
    return anniversary(start, months=terms.get("listed_months", 0))


def second_opinion(care, denied, fields, clinical, member, terms):
    """Points where the model's reading of the treatment differs from the rules."""
    if not member or not fields["admission_date"]:
        return []
    at = date.fromisoformat(fields["admission_date"])
    start = date.fromisoformat(member["FirstPolicyStartDate"])
    waiting = at < wait_ends(member, terms)
    if denied == "3.2" and not treats_listed(clinical, terms["listed"]):
        # A past or doubtful mention must not reject a claim, whoever read it.
        return ["Check clause 3.2: the listed treatment may be past or ruled out"]
    if care is None:
        return []
    read = None
    if "5.2" in care:
        read = "5.2"
    elif (
        at < start + relativedelta(days=terms.get("illness_days", 0))
        and "3.1" not in care
    ):
        read = "3.1"
    elif waiting and "3.2" in care:
        read = "3.2"
    points = []
    words = care.get(read or denied) or {}
    if read != denied or (read == "3.2" and not words["policy"]):
        why = "the model reads this treatment differently from the rules"
        if words.get("record"):
            why = f"the model reads “{words['record']}”"
            if words["policy"]:
                why += f", the policy says “{words['policy']}”"
        points.append(f"Check clause {read or denied}: {why}")
    listed = care.get("3.2", {}).get("policy") or ""
    if re.search(CATARACT, listed, re.I) and not re.search(CATARACT, clinical, re.I):
        points.append("Check clause 4.3: the model reads this as cataract surgery")
    return points


def unchecked_wait(fields, member, terms):
    """The hosted model was expected and did not answer, so a listed treatment written in
    other words could slip through the waiting period of clause 3.2."""
    if not member or not fields["admission_date"]:
        return []
    if date.fromisoformat(fields["admission_date"]) >= wait_ends(member, terms):
        return []
    return ["Check clause 3.2: the model could not be reached to read this treatment"]


def mentioned_wait(fields, clinical, member, terms, narrative):
    """A clause 3.2 condition appears outside the diagnosis and procedure, and not as past
    history. The procedure label may be unreadable, so neither pay nor deny on it."""
    if not member or not fields["admission_date"]:
        return False
    early = date.fromisoformat(fields["admission_date"]) < wait_ends(member, terms)
    return bool(
        early
        and any(
            listed_treatments(row, terms) and not re.search(PAST, row, re.I)
            for row in narrative.split("·")
        )
        and not listed_treatments(clinical, terms)
    )


def odd_days(days, nights, cut, rooms=1):
    """More room days than nights pays for days not stayed. One extra for each room is
    normal, because hospitals may count the first and the last day in it. Fewer days make
    the daily rate look high, which matters only when the rate is cut."""
    if nights is None or nights < 0:
        return None  # already an issue or a flag
    if days > nights + rooms or cut and days < nights:
        return f"Check the room days: {days} billed for a stay of {nights} nights"


def room_ratio(bundle, daily, icu_daily):
    """Return (daily limit, share of linked fees payable, what to verify)."""
    rents = [line for line in bundle["lines"] if expense(line["label"]) == "room"]
    if not rents:
        return daily, F(1), None
    fields = bundle["fields"]
    if not (fields["admission_date"] and fields["discharge_date"]):
        nights = None
    else:
        out = date.fromisoformat(fields["discharge_date"])
        nights = (out - date.fromisoformat(fields["admission_date"])).days
    for line in rents:
        printed = re.search(STAY_DAYS, line["label"], re.I)
        if "rate" not in line and printed:
            line["rate"] = line["amount"] / int(printed[1])
    stays = {
        (bool(re.search(ICU, l["label"], re.I)), F(str(l["rate"])))
        for l in rents
        if "rate" in l
    }
    if all("rate" in line for line in rents):
        days = sum(round(line["amount"] / line["rate"]) for line in rents)
        # Several stays are fine while each is within its own limit. Otherwise it is
        # unclear which cut the linked fees take, so an officer decides below.
        if all(rate <= (icu_daily if icu else daily) for icu, rate in stays):
            limit = icu_daily if all(icu for icu, _ in stays) else daily
            return limit, F(1), odd_days(days, nights, False, len(stays))
        if len(stays) == 1 and len(bundle["rooms"]) == 1:
            # A day-wise bill repeats the same room on every date.
            bundle["rooms"][0].update(rate=rents[0]["rate"], days=days)
    wards = {bool(re.search(ICU, l["label"], re.I)) for l in rents}
    # Two rooms without rates would be averaged, which could hide one above the limit.
    # OCR spells one name in several ways, so equal amounts are the same room.
    names = {re.sub(r"[^a-z]+", " ", line["label"].lower()).strip() for line in rents}
    billed = [line["amount"] for line in rents]
    mixed = len(names) > 1 and min(billed) < max(billed) > daily
    if len(bundle["rooms"]) != 1 or len(wards) > 1 or len(stays) > 1 or mixed:
        return daily, F(1), "Verify room details or multiple stays"
    room, warning = bundle["rooms"][0], None
    rent = sum(F(str(line["amount"])) for line in rents)
    if room["icu"]:
        daily = icu_daily
    if "rate" not in room:
        # The bill gives no daily rate. Derive it from the length of stay.
        if nights is None:
            return daily, F(1), "Verify room rate × days"
        room["days"] = max(nights, 1)
        room["rate"] = float(rent / room["days"])
        if rent % room["days"] or len(rents) not in (1, room["days"]):
            # Three rows for two nights may be three days, at a lower rate than this.
            warning = "Verify room rate × days"
    rate = F(str(room["rate"]))
    if abs(rate * room["days"] - rent) <= F(room["days"], 200):
        rate = rent / room["days"]  # the printed rate was rounded to paise
    else:
        warning = "Verify room rate × days"
    ratio = min(F(1), daily / rate) if rate else F(1)
    return daily, ratio, warning or odd_days(room["days"], nights, ratio < 1)


def unfamiliar_clauses(policy, denied, has_room, room_cut, cataract):
    """Clauses this claim depends on whose wording the rules do not implement."""
    relevant = {"4.1": has_room, "4.2": room_cut, "4.3": cataract}
    if denied:
        # Nothing is paid, so how much would have been does not matter.
        relevant = dict.fromkeys(("4.1", "4.2", "4.3", "5.1", "6.1"), False)
    return [
        f"Read clause {code} for this claim. Its wording is not one the rules know, so "
        "the amount shown leaves it out"
        for code in policy["unfamiliar"]
        if relevant.get(code, True)
    ]


def rupees(value):
    return "₹" + indian(rounded(value))


def indian(value):
    """1234567.5 becomes 12,34,567.50, the way every Indian bill prints it."""
    whole, _, paise = f"{value:.2f}".partition(".")
    whole = re.sub(r"(?<=\d)(?=(?:\d\d)*\d{3}$)", ",", whole)
    return whole if paise == "00" else f"{whole}.{paise}"


def rounded(value):
    return int(value + F(1, 2))


# All names that only the model recognised may together carry this share of the bill.
SMALL_SHARE = F(5, 100)


def settle_small(lines, suggested):
    """Mark the suggestions that need no officer: the model named an item printed in the policy
    with the same treatment, and a mistake could move only a small part of the bill."""
    agreed = [line for line in lines if suggested.get(line["label"], {}).get("agrees")]
    total = sum(F(str(line["amount"])) for line in lines)
    at_stake = sum(F(str(line["amount"])) for line in agreed)
    for line in agreed:
        suggested[line["label"]]["settled"] = at_stake <= total * SMALL_SHARE


def adjudicate(bundle, member, policy, reading=None):
    issues = list(bundle["issues"])
    reading = reading or dict(state="Clause reader not used", readings=[])
    suggested = {item["subject"]: item for item in reading["readings"]}
    settle_small(bundle["lines"], suggested)
    fields = bundle["fields"]
    clinical, narrative = bundle["clinical"], bundle.get("narrative", "")
    plan = member["Plan"] if member else None
    if not policy or policy["plan"] != plan:
        issues.append("Verify policy wording and plan")
        policy = None
    terms = policy["terms"] if policy else {}
    denied, age = eligibility(fields, clinical, member, terms, narrative)
    issues += second_opinion(
        reading.get("care"), denied, fields, clinical, member, terms
    )
    if reading.get("unchecked") and not denied:
        issues += unchecked_wait(fields, member, terms)
    if not denied and mentioned_wait(fields, clinical, member, terms, narrative):
        issues.append(
            f"Check the {terms['listed_months']}-month condition mentioned in the "
            "discharge summary"
        )
    present = [row for row in narrative.split("·") if not re.search(PAST, row, re.I)]
    early, _ = eligibility(fields, clinical, member, terms, " · ".join(present))
    if not denied and early == "3.1":
        issues.append("Check clause 3.1: the accident named may be an old one")
    # The diagnosis may be unreadable while the history still names excluded care.
    told = re.sub(r"\b(?:no|not|denies)\b[^.·]*", "", narrative, flags=re.I)
    if denied != "5.2" and re.search(EXCLUDED_CARE, told, re.I):
        issues.append("Check the 5.2 exclusion mentioned in the discharge summary")
    elif not denied:
        story = re.sub(r"\b(?:no|not|denies)\b[^.·]*", "", clinical, flags=re.I)
        if hint := re.search(SUGGESTS_EXCLUDED, f"{story} · {told}", re.I):
            issues.append(f"Check the 5.2 exclusion, the record says “{hint[0]}”")
    insured = int(member["SumInsured"]) if member else 0
    rooms = bundle["rooms"]
    # Without a limit we can read, the room is priced as billed and an officer checks it.
    daily, icu_daily = (
        allowance(terms[key], insured) if key in terms else F(10**9)
        for key in ("room", "icu")
    )
    daily, ratio, warning = room_ratio(bundle, daily, icu_daily)
    if warning:
        issues.append(warning)
    lines = []
    for line in bundle["lines"]:
        amount = F(str(line["amount"]))
        kind = payable_kind(line["label"], terms.get("items"))
        advice = suggested.get(line["label"]) if kind == "unknown" else None
        if advice:
            kind = advice["choice"]
            if not advice.get("settled"):
                # The price is provisional. This issue forces a human decision.
                issues.append("Confirm the clause suggested for: " + line["label"])
        value = amount
        codes = ["2.1"]
        reason = "Covered inpatient expense"
        if not policy:
            reason, value, codes = "Hold until policy verified", F(0), []
        elif denied:
            reason = DENIALS[denied].format(
                start=member["FirstPolicyStartDate"], **terms
            )
            value, codes = F(0), [denied]
        elif kind == "excluded":
            reason, value, codes = "Excluded item", F(0), ["5.1"]
        elif kind == "unknown":
            issues.append("Unmapped item: " + line["label"])
            reason, value, codes = "Verify coverage before payment", F(0), ["7.2"]
        elif kind in ("room", "linked") and ratio < 1:
            rate = F(str(rooms[0]["rate"]))
            reason = (
                f"Room billed at {rupees(rate)} a day, plan allows {rupees(daily)}"
                if kind == "room"
                else f"Paid at {float(ratio):.1%}, the same share as room rent"
            )
            value = F(rounded(amount * ratio))
            codes = ["4.1"] if kind == "room" else ["4.1", "4.2"]
        elif kind == "covered" and ratio < 1:
            codes.append("4.2")
            reason = "Unaffected by room cap"
        if advice and policy and not denied:
            reason += (
                f" · the clause reader matched it to “{advice['item']}”"
                if advice.get("settled")
                else " · suggested by clause reader"
            )
        lines.append({**line, "reason": reason, "codes": codes, "basis": value})
    subtotal = sum((l["basis"] for l in lines), F(0))
    remaining = subtotal
    steps = []

    def apply(code, label, after):
        nonlocal remaining
        steps.append(
            dict(code=code, label=label, before=rupees(remaining), after=rupees(after))
        )
        remaining = after
        for line in lines:
            if line["basis"]:
                line["codes"].append(code)

    operated = bool(re.search(CATARACT, clinical, re.I))
    if policy:
        issues += unfamiliar_clauses(policy, denied, bool(rooms), ratio < 1, operated)
    if operated and "cataract" in terms:
        cataract = allowance(terms["cataract"], insured)
        eyes = 2 if re.search(BOTH_EYES, clinical, re.I) else 1
        given = re.sub(HEDGED, " ", clinical, flags=re.I)
        # "Bilateral cataract" is a disease. Only the procedure says what was operated.
        done = bundle["chosen"].get("procedure", {}).get("value") or "cataract"
        both_done = re.search(BOTH_EYES, re.sub(HEDGED, " ", done, flags=re.I), re.I)
        care = reading.get("care")
        if remaining > cataract and (
            eyes == 2 and not both_done or not re.search(CATARACT, given, re.I)
        ):
            issues.append("Check clause 4.3: which eyes were operated in this stay")
        elif remaining > cataract and (
            care is not None
            and "3.2" not in care
            or not re.search(EYE_SURGERY, done, re.I)
        ):
            issues.append("Check clause 4.3: this stay may not be for the cataract")
        if remaining > cataract * eyes:
            apply("4.3", f"Cataract cap × {eyes} eye(s)", cataract * eyes)
    if remaining > insured:
        apply("1.3", "Sum insured, before prior utilisation", F(insured))
    percent = copay_at(age, terms)
    if remaining and percent:
        if steps and not terms["copay_last"]:
            issues.append(
                "Check clause 6.1: is the co-pay taken before or after the cap?"
            )
        apply(
            "6.1",
            f"Co-pay {percent}% at age {'unknown' if age is None else age}",
            remaining * (100 - F(str(percent))) / 100,
        )
    # Allocate final caps pro rata. Differences of rounded running totals sum exactly.
    factor = remaining / subtotal if subtotal else F(0)
    running = F(0)
    for line in lines:
        before = rounded(running)
        running += line["basis"] * factor
        if factor != 1 and line["basis"]:
            line["reason"] += (
                f". {rupees(line['basis'])} × {float(factor):.1%} after the "
                + " and ".join(LIMITS[step["code"]] for step in steps)
            )
        line.update(
            payable=rounded(running) - before,
            basis=str(line["basis"]),
            factor=str(factor),
        )
    amount = rounded(remaining)
    needed = {code for l in lines for code in l["codes"]}
    if bundle["flags"]:
        needed.add("7.4")
    if policy and not needed.issubset(policy["clauses"]):
        issues.append("Missing citation")
    billed = F(str(fields["total_billed"] or 0))
    incidentals = sum(
        (F(str(l["amount"])) for l in lines if l["codes"] == ["5.1"]), F(0)
    )
    only_incidentals = amount == rounded(billed - incidentals)
    if issues or bundle["flags"]:
        decision, why = "query", "Resolve the points below before paying"
    elif not amount:
        decision, why = "reject", lines[0]["reason"] if denied else "Nothing is payable"
    elif only_incidentals and incidentals <= MINOR_EXCLUSIONS * billed:
        decision, why = "approve", "Every covered expense is paid in full"
        if incidentals:
            why += f". {rupees(incidentals)} of personal items is not covered"
    else:
        causes = [step["label"] for step in steps]
        if ratio < 1:
            causes.insert(0, "Room above the plan limit")
        if incidentals:
            causes.append("Items not covered")
        decision, why = "partial", "Reduced for: " + ", ".join(causes).lower()
    result = ClaimResult(
        decision=decision,
        payable_amount=amount,
        fields=fields,
        fraud_flags=bundle["flags"],
    )
    return result.model_dump(), dict(
        lines=lines,
        steps=steps,
        issues=issues,
        notes=bundle["notes"],
        why=why,
        interpretation=reading,
        age=age,
        room_limit=rupees(daily),
        ratio=str(ratio),
        policy=policy,
        needed=sorted(needed),
        sources=bundle["chosen"],
        rooms=[room for room in rooms if "rate" in room],
        member=member,
    )
