"""Extract observations with page and OCR row indexes. Retain conflicting evidence."""

import re
from collections import Counter
from datetime import date
from difflib import SequenceMatcher
from decimal import Decimal

DATE = r"(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{4})"
PATTERNS = {
    "patient_name": r"^(?:patient(?: name)?|member(?: name)?|name)\s*[:\-]\s*(.+?)(?:\s+(?:date|age|dob|collected)\b.*|$)",
    "age": r"^age(?:\s*/\s*(?:sex|gender))?\s*:\s*(\d{1,3})",
    "admission_date": r"^(?:date of admission|admission date|admitted|doa)\s*:\s*"
    + DATE,
    "discharge_date": r"^(?:date of discharge|discharge date|discharged|dod)\s*:\s*"
    + DATE,
    "diagnosis": r"^(?:final |primary )?diagnosis\s*:\s*(.+?)(?:\s*\([^)]*\))?$",
    "bill_number": r"^(?:bill|invoice)\s*(?:no\.?|number|#)\s*:?\s*([\w/-]+)",
    "dob": r"^dob\s*:\s*" + DATE,
    "policy": r"^policy(?:\s+(?:number|no\.?))?\s*:\s*([\w/-]{4,})",
    "plan": r"^plan\s*:\s*(.+)",
    "insured": r"^sum insured\s*:\s*(?:rs\.?|inr|₹)?\s*([\d,]+)",
}
MONEY = r"^\W*([A-Za-z][A-Za-z &()/'\-]*?)[ .:~©;]*\s+(?:Rs\.?|INR|₹)?\s*(\d[\d, ]*(?:\.\s*\d{2})?)\.?\s*$"
ROOM = r"^room\s*:\s*(.*?)\s*@\s*(?:rs\.?|inr|₹)?\s*([\d,]+)\s*/day\s*[x×]\s*(\d+)"


def normalize(value):
    return re.sub(r"\W+", "", str(value)).casefold()


def parse_date(raw):
    a, b, c = map(int, re.split("[-/]", raw))
    return (date(a, b, c) if a > 999 else date(c, b, a)).isoformat()


def classify(text):
    for kind, pattern in [
        ("bill", r"final bill|invoice|bill no|particulars.*amount"),
        ("discharge", r"discharge summary|date of admission|diagnosis:"),
        ("id", r"sum insured|member id|starr health insurance"),
        ("prescription", r"prescription|\brx\b|mbbs"),
    ]:
        if re.search(pattern, text, re.I):
            return kind
    return "other"


def parse(rows, page):
    kind = classify(" ".join(r["text"] for r in rows))
    doc = dict(kind=kind, page=page, rows=rows, observations={}, lines=[], issues=[])
    in_table = False
    for index, row in enumerate(rows):
        text = row["text"].strip(" |")
        source = {"page": page, "row": index}
        for field, pattern in PATTERNS.items():
            match = re.search(pattern, text, re.I)
            if not match:
                continue
            value = match[1].strip(" |.")
            if field.endswith("_date") or field == "dob":
                try:
                    value = parse_date(value)
                except ValueError:
                    doc["issues"].append("Invalid calendar date")
                    continue
            doc["observations"][field] = dict(value=value, **source)
        if kind != "bill":
            continue
        match = re.search(ROOM, text, re.I)
        if match:
            doc["room"] = dict(
                icu="icu" in match[1].lower(),
                rate=int(match[2].replace(",", "")),
                days=int(match[3]),
                **source,
            )
        if re.search("particulars|description.*amount", text, re.I):
            in_table = True
            continue
        money = re.fullmatch(MONEY, text, re.I)
        if money and (
            in_table or re.search(r"\.\s*\d\d\.?$|total|room rent", text, re.I)
        ):
            label = money[1].strip()
            number = money[2].replace(" ", "")
            if re.search(r",\d\d$", number) and "." not in number:
                number = number[:-3] + "." + number[-2:]
            amount = Decimal(number.replace(",", ""))
            if amount != int(amount):
                doc["issues"].append("Fractional line requires paise review")
            line = dict(label=label, amount=float(amount), **source)
            if normalize(label) in ("total", "grandtotal", "nettotal", "totalamount"):
                doc["total"] = line
                in_table = False
                break
            if not re.match(
                r"bill|policy|age|date|patient|admitted|discharged", label, re.I
            ):
                doc["lines"].append(line)
        elif in_table and re.search(r"\d", text):
            doc["issues"].append("Unreadable bill row")
    return doc


def mismatch(doc):
    return "total" in doc and sum(
        Decimal(str(line["amount"])) for line in doc["lines"]
    ) != Decimal(str(doc["total"]["amount"]))


def read_document(image, page):
    from app.pages import read_page

    rows, jpeg = read_page(image)
    doc = parse(rows, page)
    if doc["kind"] == "bill" and (
        mismatch(doc) or doc["issues"] or not doc.get("total")
    ):
        import cv2

        # Two independent resamplings must agree on a correction, including the printed total.
        alternatives = []
        for scale in (0.86, 0.74, 1.24, 0.94, 0.68):
            new_rows, new_image = read_page(cv2.resize(image, None, fx=scale, fy=scale))
            alternatives.append((parse(new_rows, page), new_image))

        def amounts(observation):
            return [line["amount"] for line in observation["lines"]] + [
                observation.get("total", {}).get("amount")
            ]

        attempts = [amounts(doc)] + [amounts(alt) for alt, _ in alternatives]
        for candidate, other_image in alternatives:
            if (
                attempts[1:].count(amounts(candidate)) >= 2
                and candidate["lines"]
                and candidate.get("total")
                and not candidate["issues"]
            ):
                if amounts(candidate) != amounts(doc) or doc["issues"]:
                    doc, jpeg = candidate, other_image
                break
        doc["reads"] = attempts
    return doc, jpeg


def combine(docs, member, prior_bills):
    observations = {}
    issues = []
    flags = set()
    bills = {}
    for doc in docs:
        for key, item in doc["observations"].items():
            observations.setdefault(key, []).append(item)
        issues.extend(doc["issues"])
        if doc["kind"] != "bill":
            continue
        number = normalize(doc["observations"].get("bill_number", {}).get("value", ""))
        key = number or doc.get("digest", str(doc["page"]))
        if not number:
            issues.append("Verify bill number")
        if key in bills:
            if [l["amount"] for l in bills[key]["lines"]] != [
                l["amount"] for l in doc["lines"]
            ]:
                issues.append("Conflicting versions of one invoice")
            doc["copy_of"] = bills[key]["page"]
            continue
        bills[key] = doc
        if key in prior_bills:
            flags.add("duplicate_bill")
        if mismatch(doc):
            flags.add("total_mismatch")
        if not doc.get("total") or not doc["lines"]:
            issues.append("Incomplete invoice")
    chosen = {}
    for key, items in observations.items():
        winner = Counter(normalize(i["value"]) for i in items).most_common(1)[0][0]
        chosen[key] = next(i for i in items if normalize(i["value"]) == winner)
        if key in ("admission_date", "discharge_date", "diagnosis", "dob") and any(
            normalize(i["value"]) != winner for i in items
        ):
            issues.append("Conflicting " + key)
    fields = {
        key: chosen.get(key, {}).get("value")
        for key in ("patient_name", "admission_date", "discharge_date", "diagnosis")
    }
    lines = [line for bill in bills.values() for line in bill["lines"]]
    fields["total_billed"] = (
        float(sum(Decimal(str(l["amount"])) for l in lines)) if lines else None
    )
    if not all(fields.values()):
        issues.append("Missing clinical or billing evidence")
    admission, discharge = fields["admission_date"], fields["discharge_date"]
    if (
        admission
        and discharge
        and discharge < admission
        or "Invalid calendar date" in issues
    ):
        flags.add("impossible_dates")
    for doc in docs:
        seen = doc["observations"]
        start = seen.get("admission_date", {}).get("value")
        end = seen.get("discharge_date", {}).get("value")
        if start and end and end < start:
            flags.add("impossible_dates")
    if admission and discharge == admission:
        issues.append("Verify day care eligibility under 1.1")
    names = [normalize(i["value"]) for i in observations.get("patient_name", [])]
    ages = {int(i["value"]) for i in observations.get("age", [])}
    if member:
        registered = normalize(member["MemberName"])
        names.append(registered)
        # Resolve OCR confusables only against a corroborating registry identity.
        current = normalize(fields["patient_name"] or "")
        if current and current.replace("l", "i") == registered.replace("l", "i"):
            fields["patient_name"] = member["MemberName"]
            chosen["patient_name"] = {
                **chosen["patient_name"],
                "verified_by": "GetPolicy",
            }
        if any(
            i["value"] != member["DateOfBirth"] for i in observations.get("dob", [])
        ):
            flags.add("name_age_mismatch")
        if any(
            normalize(i["value"]) != normalize(member["PolicyNumber"])
            for i in observations.get("policy", [])
        ):
            issues.append("Check printed policy number")
        if admission and admission < member["DateOfBirth"]:
            flags.add("impossible_dates")
        if admission and admission < member["FirstPolicyStartDate"]:
            flags.add("impossible_dates")
    else:
        issues.append("Core membership unavailable")
    # Prefer bill and discharge identities over a lone, low-confidence handwritten outlier.
    if member and len(names) >= 4:
        document_names = []
        for doc in docs:
            item = doc["observations"].get("patient_name")
            if not item:
                continue
            value = normalize(item["value"])
            confidence = doc["rows"][item["row"]].get("confidence", 100)
            if (
                doc["kind"] == "prescription"
                and confidence < 85
                and names.count(registered) >= 3
                and SequenceMatcher(None, value, registered).ratio() >= 0.75
            ):
                doc["identity_note"] = "Weak prescription spelling, verify against ID"
                continue
            document_names.append(value)
        names = document_names + [registered]
    if len(ages) > 1 or any(
        SequenceMatcher(None, a, b).ratio() < 0.82 for a in names for b in names
    ):
        flags.add("name_age_mismatch")
    return dict(
        fields=fields,
        chosen=chosen,
        bill_keys=list(bills),
        lines=lines,
        rooms=[b["room"] for b in bills.values() if "room" in b],
        flags=sorted(flags),
        issues=list(dict.fromkeys(issues)),
    )
