"""What a covered claim is worth. Room cuts are rounded line by line, then the net
amount is shared out in whole rupees."""

import re
from datetime import date
from fractions import Fraction as F

from app.cover import DENIALS, check_cover, short_stay, unnamed_cataract
from app.policy import allowance, copay_at
from app.rulebook import copays, is_day_care, long_stay, names_day_care, rules_on
from app.schemas import ClaimResult
from app.vocabulary import (
    BOTH_EYES,
    CATARACT,
    DAY_CARE_CHARGE,
    HEDGED,
    ICU,
    STAY_DAYS,
    expense,
    payable_kind,
)

# The brief says approve means "pay in full", yet the client's labels approve claims that
# lose up to 1.5% to 5.1 incidentals and mark a 9% loss partial. Between those is a
# business choice. Confirm it with the client, then change this one number.
MINOR_EXCLUSIONS = F(5, 100)
LIMITS = {"4.3": "cataract cap", "1.3": "sum insured", "6.1": "co-pay", "2027.2": "co-pay"}
CLAIM_TYPES = dict(inpatient="Inpatient claim", daycare="Day-care claim")
RESOLVE = "Resolve the points below before paying"
# A hernia repair in a patient who also has a cataract is not a cataract claim.
EYE_SURGERY = rf"{CATARACT}|\biol\b|\blens\b|\beyes?\b|ocular"


def odd_days(days, nights, cut, rooms=1):
    """More room days than nights pays for days not stayed. One extra for each room is
    normal, because hospitals may count the first and the last day in it. Fewer days make
    the daily rate look high, which matters only when the rate is cut."""
    if nights is None or nights < 0:
        return None  # already an issue or a flag
    if days > nights + rooms or cut and days < nights:
        return f"Check the room days: {days} billed for a stay of {nights} nights"


# Each room is held to its own limit, but which cut nursing and doctors take is unclear.
MIXED_ROOMS = "Verify room details or multiple stays. Linked fees are shown without a cut"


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
        return daily, F(1), MIXED_ROOMS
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


# Stands in for a room limit we could not read. No room costs this much, and it is never shown.
UNKNOWN_LIMIT = F(10**9)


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


def price_line(line, kind, advice, denied, member, terms, cut):
    """What one line is worth before the caps: (reason, clauses, amount)."""
    if denied:
        start = member["FirstPolicyStartDate"]
        return DENIALS[denied].format(start=start, **terms), [denied], F(0)
    amount, codes, reason = F(str(line["amount"])), ["2.1"], "Covered inpatient expense"
    if cut["day_care"]:
        codes, reason = ["2.1", "2027.1"], "Covered day-care expense"
        if kind == "room":
            reason += ", without a room limit"
    if kind == "excluded":
        reason, amount, codes = "Excluded item", F(0), ["5.1"]
    elif kind == "unknown":
        reason, amount, codes = "Verify coverage before payment", F(0), ["7.2"]
    elif kind == "room" and cut["mixed"] and "rate" in line:
        allowed = cut["limits"][bool(re.search(ICU, line["label"], re.I))]
        rate = F(str(line["rate"]))
        if rate > allowed:
            amount, codes = F(rounded(amount * allowed / rate)), ["4.1"]
            reason = f"Billed at {rupees(rate)} a day, plan allows {rupees(allowed)}"
    elif kind in ("room", "linked") and cut["ratio"] < 1:
        amount = F(rounded(amount * cut["ratio"]))
        codes = ["4.1"] if kind == "room" else ["4.1", "4.2"]
        if kind == "room":
            reason = f"Room billed at {rupees(cut['rate'])} a day, "
            reason += f"plan allows {rupees(cut['daily'])}"
        else:
            reason = f"Paid at {float(cut['ratio']):.1%}, the same share as room rent"
    elif kind == "covered" and cut["ratio"] < 1:
        reason, codes = "Unaffected by room cap", ["2.1", "4.2"]
    if advice:
        reason += (
            f" · the clause reader matched it to “{advice['item']}”"
            if advice.get("settled")
            else " · suggested by clause reader"
        )
    return reason, codes, amount


def cataract_limit(bundle, terms, insured, care, claimed):
    """Clause 4.3: (limit for this stay, eyes, what to check). The limit is None when the
    stay is not for a cataract."""
    clinical = bundle["clinical"]
    if "cataract" not in terms:
        return None, 0, None
    limit = allowance(terms["cataract"], insured)
    if not re.search(CATARACT, clinical, re.I):
        unnamed = claimed > limit and unnamed_cataract(bundle)
        doubt = f"Check clause 4.3: a cataract operation is paid up to {rupees(limit)} per eye"
        return None, 0, doubt if unnamed else None
    given = re.sub(HEDGED, " ", clinical, flags=re.I)
    # "Bilateral cataract" is a disease. Only the procedure says what was operated.
    done = bundle["chosen"].get("procedure", {}).get("value") or "cataract"
    certain = re.sub(HEDGED, " ", done, flags=re.I)
    both_done = re.search(BOTH_EYES, certain, re.I)
    both_ill = re.search(BOTH_EYES, clinical, re.I)
    one_done = not both_done and re.search(r"\b(?:left|right|lt|rt)\b", certain, re.I)
    eyes = 2 if both_ill and not one_done else 1
    doubt = None
    if claimed > limit:
        if both_ill and not both_done or not re.search(CATARACT, given, re.I):
            doubt = "Check clause 4.3: which eyes were operated in this stay"
        elif care is not None and "3.2" not in care or not re.search(EYE_SURGERY, done, re.I):
            doubt = "Check clause 4.3: this stay may not be for the cataract"
    return limit * eyes, eyes, doubt


def share_out(lines, steps, subtotal, payable):
    """Spread the caps and the co-pay over the lines. Differences of rounded running totals
    always add up to the payable amount."""
    factor = payable / subtotal if subtotal else F(0)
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


def decide(amount, lines, steps, billed, doubtful, denied, room_cut):
    """The decision and one sentence that explains it."""
    if doubtful:
        return "query", RESOLVE
    if not amount:
        return "reject", lines[0]["reason"] if denied else "Nothing is payable"
    incidentals = sum((F(str(l["amount"])) for l in lines if l["codes"] == ["5.1"]), F(0))
    only_incidentals = amount == rounded(billed - incidentals)
    if only_incidentals and incidentals <= MINOR_EXCLUSIONS * billed:
        why = "Every covered expense is paid in full"
        if incidentals:
            why += f". {rupees(incidentals)} of personal items is not covered"
        return "approve", why
    causes = [step["label"] for step in steps]
    if room_cut:
        causes.insert(0, "Room above the plan limit")
    if incidentals:
        causes.append("Items not covered")
    return "partial", "Reduced for: " + ", ".join(causes).lower()


def adjudicate(bundle, member, policy, reading=None, in_network=True):
    """The whole calculation, in the order of the policy: is the stay covered, what is each
    line worth, then the caps, then the co-pay. Any open point makes it a query. The network
    is True, False or None when nobody knows yet."""
    issues = list(bundle["issues"])
    reading = reading or dict(state="Clause reader not used", readings=[])
    suggested = {item["subject"]: item for item in reading["readings"]}
    settle_small(bundle["lines"], suggested)
    fields, rooms = bundle["fields"], bundle["rooms"]
    if not policy or policy["plan"] != (member["Plan"] if member else None):
        issues.append("Verify policy wording and plan")
        policy = None
    book = rules_on(fields["admission_date"])
    day_care = book.day_care and is_day_care(bundle)
    if policy:
        policy = policy | dict(clauses=policy["clauses"] | book.clauses)
    terms = policy["terms"] if policy else {}
    denied, age, doubts = check_cover(bundle, member, terms, reading)
    issues += doubts

    insured = int(member["SumInsured"]) if member else 0
    # Without a limit we can read, the room is priced as billed and an officer checks it.
    daily, icu_daily = (
        allowance(terms[key], insured) if key in terms else UNKNOWN_LIMIT
        for key in ("room", "icu")
    )
    limits = (daily, icu_daily)
    # Day care needs no 24 hours, clause 4.3 pays cataract surgery, and a denied claim stays denied.
    exempt = day_care or denied or re.search(CATARACT, bundle["clinical"], re.I)
    short = None if exempt else short_stay(bundle)
    if short:
        issues.append(short)
    daily, ratio, warning = room_ratio(bundle, daily, icu_daily)
    if day_care:
        if (warning or ratio < 1) and long_stay(bundle):
            issues.append(
                "Check the claim type: these papers say day care, yet show more than one day. "
                "The room limit would apply to an inpatient claim"
            )
        if not denied and not names_day_care(bundle):
            issues.append("Check clause 2027.1: no treatment on the day-care list is named")
        daily, ratio, warning = UNKNOWN_LIMIT, F(1), None
    if warning:
        issues.append(warning)
    cut = dict(
        day_care=day_care,
        daily=daily,
        ratio=ratio,
        rate=F(str(rooms[0]["rate"])) if ratio < 1 else None,
        mixed=warning == MIXED_ROOMS,
        limits=limits,
    )

    lines = []
    for line in bundle["lines"]:
        kind = payable_kind(line["label"], terms.get("items"))
        if day_care and kind == "unknown" and re.search(DAY_CARE_CHARGE, line["label"], re.I):
            kind = "covered"
        advice = suggested.get(line["label"]) if kind == "unknown" else None
        if advice:
            kind = advice["choice"]
            if not advice.get("settled"):
                # The price is provisional. This issue forces a human decision.
                issues.append("Confirm the clause suggested for: " + line["label"])
        if not policy:
            reason, codes, value = "Hold until policy verified", [], F(0)
        else:
            if kind == "unknown" and not denied:
                issues.append("Unmapped item: " + line["label"])
            reason, codes, value = price_line(line, kind, advice, denied, member, terms, cut)
        lines.append({**line, "reason": reason, "codes": codes, "basis": value})

    subtotal = remaining = sum((line["basis"] for line in lines), F(0))
    steps = []

    def apply(codes, label, after):
        nonlocal remaining
        step = dict(code=codes[-1], label=label, before=rupees(remaining), after=rupees(after))
        steps.append(step)
        remaining = after
        for line in lines:
            if line["basis"]:
                line["codes"] += codes

    if policy:
        operated = bool(re.search(CATARACT, bundle["clinical"], re.I))
        issues += unfamiliar_clauses(policy, denied, bool(rooms) and not day_care, ratio < 1, operated)
    limit, eyes, doubt = cataract_limit(bundle, terms, insured, reading.get("care"), remaining)
    if doubt:
        issues.append(doubt)
    if limit is not None and remaining > limit:
        apply(["4.3"], f"Cataract cap × {eyes} eye(s)", limit)
    uncapped = remaining
    if remaining > insured:
        apply(["1.3"], "Sum insured, before prior utilisation", F(insured))
    by_plan = copay_at(age, terms)
    if remaining and in_network is None and book.outside:
        inside, outside = (
            rupees(remaining * (100 - F(str(copays(book, by_plan, known)[0]))) / 100)
            for known in (True, False)
        )
        issues.append(
            f"Set whether {bundle.get('hospital') or 'this hospital'} is in the network. "
            f"In the network pays {inside}, the amount shown. Outside pays {outside}"
        )
    percent, label, codes = copays(book, by_plan, in_network)
    if remaining and percent:
        if steps and by_plan and not terms["copay_last"]:
            issues.append("Check clause 6.1: is the co-pay taken before or after the cap?")
        label = label or f"Co-pay {percent}% at age {'unknown' if age is None else age}"
        share = (100 - F(str(percent))) / 100
        apply(codes, label, remaining * share)
        if uncapped > insured:
            other = min(F(insured), uncapped * share)
            issues.append(
                "Choose the order of the sum insured and the co-pay, which the policy leaves open. "
                f"Sum insured first (§6.1) pays {rupees(remaining)}, the amount shown. "
                f"Co-pay first (§1.3) pays {rupees(other)}, "
                f"{rupees(other - remaining)} more"
            )
    share_out(lines, steps, subtotal, remaining)
    amount = rounded(remaining)

    needed = {code for line in lines for code in line["codes"]}
    if bundle["flags"]:
        needed.add("7.4")
    if short:
        needed.add("1.1")
    if policy and not needed.issubset(policy["clauses"]):
        issues.append("Missing citation")
    billed = F(str(fields["total_billed"] or 0))
    doubtful = bool(issues or bundle["flags"])
    decision, why = decide(amount, lines, steps, billed, doubtful, denied, ratio < 1)
    claim_type = "daycare" if day_care else "inpatient"
    result = ClaimResult(
        claim_type=claim_type,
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
        why=f"{CLAIM_TYPES[claim_type]}. {why}",
        rulebook=book.name,
        network=in_network,
        hospital=bundle.get("hospital"),
        interpretation=reading,
        age=age,
        room_limit=rupees(daily) if daily < UNKNOWN_LIMIT else None,
        ratio=str(ratio),
        policy=policy,
        needed=sorted(needed),
        sources=bundle["chosen"],
        rooms=[room for room in rooms if "rate" in room],
        member=member,
    )
