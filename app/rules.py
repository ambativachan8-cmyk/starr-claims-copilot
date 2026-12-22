"""Rules for inpatient claims. Round individual room adjustments, then allocate the net in rupees."""

import re
from datetime import date
from fractions import Fraction as F
from pathlib import Path
from hashlib import sha256
from functools import lru_cache

import pymupdf
from dateutil.relativedelta import relativedelta

from app.schemas import ClaimResult
from app.vocabulary import (
    ACCIDENT,
    BOTH_EYES,
    CATARACT,
    EXCLUDED_CARE,
    HEDGED,
    ICU,
    PAST,
    SPECIFIC_WAIT,
    SUGGESTS_EXCLUDED,
    expense,
    treats_listed,
)

# Normal daily room cap (None = 1% SI), cataract per eye, co-pay percent, minimum age.
PLANS = {
    "SMART": (None, 40000, 10, 61),
    "FAMILY": (6000, 35000, 0, 0),
    "SENIOR": (5000, 30000, 20, 0),
}
ILLNESS_DAYS, LISTED_MONTHS = 30, 24
# The brief says approve means "pay in full", yet the client's labels approve claims that
# lose up to 1.5% to 5.1 incidentals and mark a 9% loss partial. Between those is a
# business choice. Confirm it with the client, then change this one number.
MINOR_EXCLUSIONS = F(5, 100)
LIMITS = {"4.3": "cataract cap", "1.3": "sum insured", "6.1": "co-pay"}
DENIALS = {
    "3.1": "Illness within 30 days of cover starting on {start}",
    "3.2": "This treatment is covered only 24 months after {start}",
    "5.2": "This kind of treatment is excluded",
}


@lru_cache
def wording(directory, plan):
    if plan not in PLANS:
        raise ValueError("Unknown plan")
    file = Path(directory) / f"{plan.lower()}_policy_wording.pdf"
    data = file.read_bytes()
    clauses = {}
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        for number, page in enumerate(pdf, 1):
            text = " ".join(page.get_text().split())
            for match in re.finditer(
                # A clause ends at the next clause number or section heading, not at a
                # sentence that happens to end in "Section 4."
                r"(?:^| )(\d+\.\d+) (.*?)(?= \d+\.\d+ | \d+\. [A-Z]|$)",
                text,
            ):
                clauses[match[1]] = dict(page=number, text=match[2])
    return dict(
        plan=plan, file=file.name, sha256=sha256(data).hexdigest(), clauses=clauses
    )


def limits_in_use(plan):
    """Every number these rules take from the policy, with the clause it came from."""
    room, cataract, percent, min_age = PLANS[plan]
    # SMART's limits are a percentage of the sum insured. The others are rupees.
    limits = {
        "Normal room, per day": ("4.1", room or 1),
        "ICU, per day": ("4.1", 2 * (room or 1)),
        "Cataract, per eye": ("4.3", cataract),
        "Co-pay": ("6.1", percent),
        "Wait for illness": ("3.1", ILLNESS_DAYS),
        "Wait for listed treatments": ("3.2", LISTED_MONTHS),
    }
    if min_age:
        limits["Co-pay from age"] = ("6.1", min_age)
    return limits


def outdated_limits(policy):
    """Rules whose number is no longer printed in the clause. Needs no model."""
    changed = []
    for subject, (code, held) in limits_in_use(policy["plan"]).items():
        text = policy["clauses"].get(code, {}).get("text")
        if text is None:
            continue
        printed = [int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", text)]
        # A plan without co-pay must not mention a percentage.
        if held not in printed if held else re.search(r"\d|per ?cent", text):
            changed.append(f"Policy §{code} no longer matches our rule: {subject}")
    return changed


def eligibility(fields, clinical, member, narrative=""):
    """Return the clause that denies the whole claim, if any, and age at admission."""
    if not member or not fields["admission_date"]:
        return None, None
    at = date.fromisoformat(fields["admission_date"])
    age = relativedelta(at, date.fromisoformat(member["DateOfBirth"])).years
    if not fields["diagnosis"]:
        return None, age  # the co-pay still applies
    start = date.fromisoformat(member["FirstPolicyStartDate"])
    given = re.sub(r"\b(?:no|not|denies)\b[^.·]*", "", clinical, flags=re.I)
    if re.search(EXCLUDED_CARE, given, re.I):
        return "5.2", age
    # "No history of accident" is not evidence of one.
    positive = re.sub(r"\bno\b[^.·]*", "", f"{clinical} . {narrative}", flags=re.I)
    if at < start + relativedelta(days=ILLNESS_DAYS) and not re.search(
        ACCIDENT, positive, re.I
    ):
        return "3.1", age
    if at < start + relativedelta(months=LISTED_MONTHS) and re.search(
        SPECIFIC_WAIT, clinical, re.I
    ):
        return "3.2", age
    return None, age


def second_opinion(care, denied, fields, clinical, member):
    """Points where the model's reading of the treatment differs from the rules."""
    if not member or not fields["admission_date"]:
        return []
    at = date.fromisoformat(fields["admission_date"])
    start = date.fromisoformat(member["FirstPolicyStartDate"])
    waiting = at < start + relativedelta(months=LISTED_MONTHS)
    if denied == "3.2" and not treats_listed(clinical):
        # A past or doubtful mention must not reject a claim, whoever read it.
        return ["Check clause 3.2: the listed treatment may be past or ruled out"]
    if care is None:
        return []
    read = None
    if "5.2" in care:
        read = "5.2"
    elif at < start + relativedelta(days=ILLNESS_DAYS) and "3.1" not in care:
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


def unchecked_wait(fields, member):
    """The hosted model was expected and did not answer, so a listed treatment written in
    other words could slip through the 24-month wait."""
    if not member or not fields["admission_date"]:
        return []
    start = date.fromisoformat(member["FirstPolicyStartDate"])
    ends = start + relativedelta(months=LISTED_MONTHS)
    if date.fromisoformat(fields["admission_date"]) >= ends:
        return []
    return ["Check clause 3.2: the model could not be reached to read this treatment"]


def mentioned_wait(fields, clinical, member, narrative):
    """A 24-month condition appears outside the diagnosis and procedure, and not as past
    history. The procedure label may be unreadable, so neither pay nor deny on it."""
    if not member or not fields["admission_date"]:
        return False
    start = date.fromisoformat(member["FirstPolicyStartDate"])
    early = date.fromisoformat(fields["admission_date"]) < start + relativedelta(
        months=LISTED_MONTHS
    )
    return bool(
        early
        and any(
            re.search(SPECIFIC_WAIT, row, re.I) and not re.search(PAST, row, re.I)
            for row in narrative.split("·")
        )
        and not re.search(SPECIFIC_WAIT, clinical, re.I)
    )


def room_ratio(bundle, plan_limit, insured):
    """Return (daily limit, share of linked fees payable, what to verify)."""
    daily = F(plan_limit) if plan_limit is not None else F(insured, 100)
    rents = [line for line in bundle["lines"] if expense(line["label"]) == "room"]
    if not rents:
        return daily, F(1), None
    stays = {
        (bool(re.search(ICU, l["label"], re.I)), F(str(l["rate"])))
        for l in rents
        if "rate" in l
    }
    if all("rate" in line for line in rents):
        # Several stays are fine while each is within its own limit. Otherwise it is
        # unclear which cut the linked fees take, so an officer decides below.
        if all(rate <= daily * (2 if icu else 1) for icu, rate in stays):
            return daily * (2 if all(icu for icu, _ in stays) else 1), F(1), None
        if len(stays) == 1 and len(bundle["rooms"]) == 1:
            # A day-wise bill repeats the same room on every date.
            total = sum(F(str(line["amount"])) for line in rents)
            bundle["rooms"][0]["days"] = int(total / F(str(rents[0]["rate"])))
    wards = {bool(re.search(ICU, l["label"], re.I)) for l in rents}
    if len(bundle["rooms"]) != 1 or len(wards) > 1:
        return daily, F(1), "Verify room details or multiple stays"
    room = bundle["rooms"][0]
    rent = sum(F(str(line["amount"])) for line in rents)
    if room["icu"]:
        daily *= 2
    if "rate" not in room:
        # The bill gives no daily rate. Derive it from the length of stay.
        fields = bundle["fields"]
        if not (fields["admission_date"] and fields["discharge_date"]):
            return daily, F(1), "Verify room rate × days"
        stay = date.fromisoformat(fields["discharge_date"]) - date.fromisoformat(
            fields["admission_date"]
        )
        room["days"] = max(stay.days, 1)
        room["rate"] = float(rent / room["days"])
    rate = F(str(room["rate"]))
    warning = None if rate * room["days"] == rent else "Verify room rate × days"
    return daily, min(F(1), daily / rate) if rate else F(1), warning


def rupees(value):
    return "₹" + indian(rounded(value))


def indian(value):
    """1234567.5 becomes 12,34,567.50, the way every Indian bill prints it."""
    whole, _, paise = f"{value:.2f}".partition(".")
    whole = re.sub(r"(?<=\d)(?=(?:\d\d)*\d{3}$)", ",", whole)
    return whole if paise == "00" else f"{whole}.{paise}"


def rounded(value):
    return int(value + F(1, 2))


def adjudicate(bundle, member, policy, reading=None):
    issues = list(bundle["issues"])
    reading = reading or dict(state="Clause reader not used", readings=[])
    suggested = {item["subject"]: item for item in reading["readings"]}
    fields = bundle["fields"]
    clinical, narrative = bundle["clinical"], bundle.get("narrative", "")
    denied, age = eligibility(fields, clinical, member, narrative)
    issues += second_opinion(reading.get("care"), denied, fields, clinical, member)
    if reading.get("unchecked") and not denied:
        issues += unchecked_wait(fields, member)
    if not denied and mentioned_wait(fields, clinical, member, narrative):
        issues.append("Check the 24-month condition mentioned in the discharge summary")
    # The diagnosis may be unreadable while the history still names excluded care.
    told = re.sub(r"\b(?:no|not|denies)\b[^.·]*", "", narrative, flags=re.I)
    if denied != "5.2" and re.search(EXCLUDED_CARE, told, re.I):
        issues.append("Check the 5.2 exclusion mentioned in the discharge summary")
    elif not denied:
        story = re.sub(r"\b(?:no|not|denies)\b[^.·]*", "", clinical, flags=re.I)
        if hint := re.search(SUGGESTS_EXCLUDED, f"{story} · {told}", re.I):
            issues.append(f"Check the 5.2 exclusion, the record says “{hint[0]}”")
    plan = member["Plan"] if member else None
    insured = int(member["SumInsured"]) if member else 0
    if not policy or policy["plan"] != plan or plan not in PLANS:
        issues.append("Verify policy wording and plan")
        policy = None
    else:
        issues += outdated_limits(policy)
    limit, cataract, percent, min_age = PLANS[plan] if policy else (0, 0, 0, 0)
    rooms = bundle["rooms"]
    daily, ratio, warning = room_ratio(bundle, limit, insured)
    if warning:
        issues.append(warning)
    lines = []
    for line in bundle["lines"]:
        amount = F(str(line["amount"]))
        kind = expense(line["label"])
        advice = suggested.get(line["label"]) if kind == "unknown" else None
        if advice:
            # Price the line provisionally. The issue below forces a human decision.
            kind = advice["choice"]
            issues.append("Confirm the clause suggested for: " + line["label"])
        value = amount
        codes = ["2.1"]
        reason = "Covered inpatient expense"
        if not policy:
            reason, value, codes = "Hold until policy verified", F(0), []
        elif denied:
            reason = DENIALS[denied].format(start=member["FirstPolicyStartDate"])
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
            reason += " · suggested by clause reader"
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

    if re.search(CATARACT, bundle["clinical"], re.I):
        eyes = 2 if re.search(BOTH_EYES, clinical, re.I) else 1
        given = re.sub(HEDGED, " ", clinical, flags=re.I)
        if remaining > cataract and (
            eyes == 2 or not re.search(CATARACT, given, re.I)
        ):
            issues.append("Check clause 4.3: which eyes were operated in this stay")
        if remaining > cataract * eyes:
            apply("4.3", f"Cataract cap × {eyes} eye(s)", F(cataract * eyes))
    if remaining > insured:
        apply("1.3", "Sum insured, before prior utilisation", F(insured))
    # SENIOR pays its share at any age, so an unreadable admission date changes nothing.
    due = percent and (not min_age or age is not None and age >= min_age)
    if remaining and due:
        apply(
            "6.1",
            f"Co-pay {percent}% at age {age or 'unknown'}",
            remaining * F(100 - percent, 100),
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
