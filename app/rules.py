"""Rules for inpatient claims. Round individual room adjustments, then allocate the net in rupees."""

import re
from datetime import date
from fractions import Fraction as F
from pathlib import Path
from hashlib import sha256
from functools import lru_cache

import pymupdf
from dateutil.relativedelta import relativedelta

from app.extract import normalize
from app.schemas import ClaimResult

# Normal daily room cap (None = 1% SI), cataract per eye, co-pay percent, minimum age.
PLANS = {
    "SMART": (None, 40000, 10, 61),
    "FAMILY": (6000, 35000, 0, 0),
    "SENIOR": (5000, 30000, 20, 0),
}
EXCLUDED = (
    "admission kit",
    "toiletries",
    "attendant charges",
    "documentation charges",
    "gloves",
    "diet charges for attendant",
    "telephone charges",
    "cosmetic charges",
)
LINKED = (
    "nursing",
    "doctor visit",
    "surgeon",
    "anaesthetist",
    "anesthetist",
    "ot charges",
    "operation theatre",
)
COVERED = (
    "pharmacy",
    "implant",
    "consumable",
    "diagnostic",
    "medicine",
    "lab charges",
    "consumabies",
)
SPECIFIC = r"cataract|inguinal hernia|knee replacement|hysterectomy|kidney stone"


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
                r"(?:^| )(\d+\.\d+) (.*?)(?= \d+\.(?:\d+)? |$)", text
            ):
                clauses[match[1]] = dict(page=number, text=match[2])
    return dict(
        plan=plan, file=file.name, sha256=sha256(data).hexdigest(), clauses=clauses
    )


def category(label):
    key = normalize(label)
    if key in map(normalize, EXCLUDED):
        return "excluded"
    if key in ("roomrent", "icurent", "roomcharges", "icucharges"):
        return "room"
    for labels, kind in ((LINKED, "linked"), (COVERED, "covered")):
        if any(key.startswith(normalize(name)) for name in labels):
            return kind
    return "unknown"


def eligibility(fields, member):
    if not member or not fields["admission_date"] or not fields["diagnosis"]:
        return None, None
    at = date.fromisoformat(fields["admission_date"])
    age = relativedelta(at, date.fromisoformat(member["DateOfBirth"])).years
    start = date.fromisoformat(member["FirstPolicyStartDate"])
    diagnosis = fields["diagnosis"].lower()
    if re.search(
        "cosmetic treatment|self-inflicted injury|treatment outside india", diagnosis
    ):
        return "5.2", age
    if at < start + relativedelta(days=30) and not re.search(
        "accident|trauma|fracture", diagnosis
    ):
        return "3.1", age
    if at < start + relativedelta(months=24) and re.search(SPECIFIC, diagnosis):
        return "3.2", age
    return None, age


def rounded(value):
    return int(value + F(1, 2))


def adjudicate(bundle, member, policy):
    issues = list(bundle["issues"])
    fields = bundle["fields"]
    denied, age = eligibility(fields, member)
    plan = member["Plan"] if member else None
    insured = int(member["SumInsured"]) if member else 0
    if not policy or policy["plan"] != plan or plan not in PLANS:
        issues.append("Verify policy wording and plan")
        policy = None
    limit, cataract, percent, min_age = PLANS[plan] if policy else (0, 0, 0, 0)
    daily = F(limit) if limit is not None else F(insured, 100)
    ratio = F(1)
    rooms = bundle["rooms"]
    rents = [line for line in bundle["lines"] if category(line["label"]) == "room"]
    if len(rooms) == len(rents) == 1 and rooms[0]["rate"] > 0:
        room = rooms[0]
        daily *= 2 if room["icu"] else 1
        ratio = min(F(1), daily / room["rate"])
        if room["rate"] * room["days"] != rents[0]["amount"]:
            issues.append("Verify room rate × days")
    elif rooms or rents:
        issues.append("Verify room details or multiple stays")
    lines = []
    for line in bundle["lines"]:
        amount = F(str(line["amount"]))
        kind = category(line["label"])
        value = amount
        codes = ["2.1"]
        reason = "Covered inpatient expense"
        if not policy:
            reason, value, codes = "Hold until policy verified", F(0), []
        elif denied:
            reason, value, codes = (
                "Coverage exclusion or waiting period",
                F(0),
                [denied],
            )
        elif kind == "excluded":
            reason, value, codes = "Excluded item", F(0), ["5.1"]
        elif kind == "unknown":
            issues.append("Unmapped item: " + line["label"])
            reason, value, codes = "Verify coverage before payment", F(0), ["7.2"]
        elif kind in ("room", "linked") and ratio < 1:
            reason = f"{amount} × {daily}/{rooms[0]['rate']}"
            value = F(rounded(amount * ratio))
            codes = ["4.1"] if kind == "room" else ["4.1", "4.2"]
        elif kind == "covered" and ratio < 1:
            codes.append("4.2")
            reason = "Unaffected by room cap"
        lines.append({**line, "reason": reason, "codes": codes, "basis": value})
    subtotal = sum((l["basis"] for l in lines), F(0))
    remaining = subtotal
    steps = []

    def apply(code, label, after):
        nonlocal remaining
        steps.append(
            dict(code=code, label=label, before=str(remaining), after=str(after))
        )
        remaining = after
        for line in lines:
            if line["basis"]:
                line["codes"].append(code)

    if re.search("cataract", fields["diagnosis"] or "", re.I):
        eyes = 2 if re.search(r"\bbilateral\b", fields["diagnosis"], re.I) else 1
        if remaining > cataract * eyes:
            apply("4.3", f"Cataract cap × {eyes} eye(s)", F(cataract * eyes))
    if remaining > insured:
        apply("1.3", "Sum insured, before prior utilisation", F(insured))
    if remaining and percent and age is not None and age >= min_age:
        apply(
            "6.1", f"Co-pay {percent}% at age {age}", remaining * F(100 - percent, 100)
        )
    # Allocate final caps pro rata. Differences of rounded running totals sum exactly.
    factor = remaining / subtotal if subtotal else F(0)
    running = F(0)
    for line in lines:
        before = rounded(running)
        running += line["basis"] * factor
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
    decision = (
        "reject"
        if not amount
        else "partial"
        if amount < fields["total_billed"]
        else "approve"
    )
    if issues or bundle["flags"]:
        decision = "query"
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
        age=age,
        room_limit=str(daily),
        ratio=str(ratio),
        policy=policy,
        needed=sorted(needed),
        sources=bundle["chosen"],
        rooms=rooms,
        member=member,
    )
