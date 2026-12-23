"""Join the pages of one claim: count each bill once, check who the papers belong to, and
pick the facts that the rules will use. Conflicts become issues for an officer."""

import re
from collections import Counter
from datetime import date, timedelta
from difflib import SequenceMatcher

from dateutil.relativedelta import relativedelta

from app.extract import PAISE, UNREADABLE, adds_up_exactly, line_sum, mismatch, normalize
from app.readings import amounts, confidence, name_confidence
from app.vocabulary import INSTITUTION


def lookalike(serial):
    """A bill number with the letters and digits that a scan confuses made equal."""
    return serial.translate(str.maketrans("oilsbzgq", "01158269"))


def same_serial(first, second):
    """Also accept a stroke read twice. "327/IP" on one photo was "327/I1P" on the next.
    1001 and 1101 are equally long, so there no stroke was added and the numbers differ."""
    first, second = lookalike(first), lookalike(second)
    once = [re.sub(r"(.)\1+", r"\1", serial) for serial in (first, second)]
    return first == second or len(first) != len(second) and once[0] == once[1]


def same_rows(first, second):
    """As many rows, and at least half of the amounts equal. A blurred copy loses a few."""
    ours, theirs = (Counter(line["amount"] for line in b["lines"]) for b in (first, second))
    shared = (ours & theirs).total()
    return ours.total() == theirs.total() and shared * 2 >= ours.total()


def join_bills(docs):
    """Count each invoice once: drop repeated pages, append continuation pages."""
    bills, issues = {}, []
    for doc in docs:
        if doc["kind"] != "bill":
            continue
        serial = normalize(doc["observations"].get("bill_number", {}).get("value", ""))
        if serial.isdigit():
            # Bare serial numbers repeat across hospitals. Scope them to the letterhead.
            serial = normalize(doc["rows"][0]["text"]) + serial
        unfinished = [
            key
            for key, bill in bills.items()
            if not bill["total"] or bill["total"].get("carried")
        ]
        if serial not in bills and doc.get("part", 1) > 1 and len(unfinished) == 1:
            # "Sheet 2 of 2" belongs to the only unfinished bill, whatever its number says.
            serial = unfinished[0]
        if not serial:
            issues.append("Verify bill number")
            serial = doc.get("digest", str(doc["page"]))
        if serial not in bills and doc.get("total"):
            # The same amounts are one bill photographed twice, whatever number we read.
            # Paying twice is worse than asking which number is right. Two invoices can
            # share a total by chance, but then their rows differ.
            for key, seen in bills.items():
                same = (seen["total"] or {}).get("amount") == doc["total"]["amount"]
                if same and same_rows(seen, doc):
                    if not same_serial(serial, key):
                        issues.append(
                            "Two bills with the same total but different numbers"
                        )
                    serial = key
                    break
        bill = bills.get(serial)
        if bill is None:
            bills[serial] = dict(
                pages=[amounts(doc)],
                first=doc["page"],
                lines=list(doc["lines"]),
                total=doc.get("total"),
                room=doc.get("room"),
                given_back=doc.get("given_back", 0),
                issues=list(doc["issues"]),
            )
        elif amounts(doc) in bill["pages"]:
            doc["copy_of"] = bill["first"]
        elif (
            bill["total"] is None
            or bill["total"].get("carried")
            or not doc.get("total")
        ):
            bill["pages"].append(amounts(doc))
            bill["lines"] += doc["lines"]
            bill["issues"] += doc["issues"]
            bill["given_back"] += doc.get("given_back", 0)
            if doc.get("total") and not doc["total"].get("carried"):
                bill["total"] = doc["total"]
            if "rate" not in (bill["room"] or {}):
                bill["room"] = doc.get("room") or bill["room"]
        else:
            same_total = doc["total"]["amount"] == bill["total"]["amount"]
            if not same_total or mismatch(doc) == mismatch(bill):
                issues.append("Conflicting versions of one invoice")
            elif mismatch(bill):
                # Same number and total. The copy that adds up is the one we read well.
                bill.update({key: doc[key] for key in ("lines", "issues")})
            doc["copy_of"] = bill["first"]
        if doc.get("total", {}).get("carried") and mismatch(doc):
            # The hospital's own "Carried forward" says that we lost a row.
            bills[serial]["issues"].append(UNREADABLE)
    for bill in bills.values():
        if bill["total"] and bill["lines"] and not mismatch(bill):
            # Page one of two has no total to check. Once joined, the sum proves every row.
            proven = {UNREADABLE, PAISE} if adds_up_exactly(bill) else {UNREADABLE}
            bill["issues"] = [i for i in bill["issues"] if i not in proven]
    return bills, issues


def same_person(name, registered):
    """Every registered name part must appear, allowing initials and small misreadings."""
    if SequenceMatcher(None, normalize(name), normalize(registered)).ratio() >= 0.9:
        return True
    parts = name.casefold().replace(".", " ").split()
    return all(
        any(
            SequenceMatcher(None, part, wanted).ratio() >= 0.6
            # "K" and "Kr." both stand for Kumar.
            or (len(part) < 4 and re.match(".*".join(map(re.escape, part)), wanted))
            for part in parts
        )
        for wanted in registered.casefold().split()
    )


def other_policy(doc, expected):
    """A clearly printed different number is evidence. A smudged one is not."""
    item = doc["observations"].get("policy")
    if not item or normalize(item["value"]) == normalize(expected):
        return False
    shape = [
        re.sub(r"\d", "9", re.sub(r"[a-z]", "A", normalize(v)))
        for v in (item["value"], expected)
    ]
    return shape[0] == shape[1] or confidence(doc, "policy") >= 80


def check_identity(docs, member, admission):
    """Compare every page with the core record. Return a flag and notes on weak evidence."""
    mismatched, notes = False, []
    ages = [
        int(doc["observations"]["age"]["value"])
        for doc in docs
        if "age" in doc["observations"] and not doc["observations"]["age"].get("unseen")
    ]
    if member and admission:
        born = date.fromisoformat(member["DateOfBirth"])
        ages.append(relativedelta(date.fromisoformat(admission), born).years)
        # "173" or "1" for 73 is a damaged number, not another person.
        real = str(ages[-1])
        ages = [a for a in ages if a < 111 and (str(a) not in real or a == ages[-1])]
    # One year of slack covers a birthday between booking and admission.
    if ages and max(ages) - min(ages) > 1:
        mismatched = True
    names = [
        (doc, doc["observations"]["patient_name"])
        for doc in docs
        if "patient_name" in doc["observations"]
    ]
    if not names:
        return mismatched, notes
    reference = member["MemberName"] if member else names[0][1]["value"]
    for doc, item in names:
        if same_person(item["value"], reference):
            continue
        if name_confidence(doc) < 85:
            # "ACE SEY" on a smudged page is our failure to read, not another person.
            doc["identity_note"] = "Unclear name, compare it with the ID"
            notes.append(f"Page {doc['page'] + 1}: {doc['identity_note'].lower()}")
        else:
            mismatched = True
    for doc in docs:
        item = doc["observations"].get("dob", {})
        born = item.get("value")
        # A birth date after admission is a misread label, not another person.
        if member and born and (not admission or born < admission):
            if item.get("unseen"):
                continue
            mismatched |= born != member["DateOfBirth"]
    return mismatched, notes


def story(doc):
    """What a discharge summary says about the patient. "City Hospital & Trauma Centre" is
    a letterhead, not an accident, so start at the first patient detail."""
    if doc["kind"] != "discharge":
        return ""
    start = min((item["row"] for item in doc["observations"].values()), default=0)
    text = " · ".join(row["text"] for row in doc["rows"][start:])
    return re.sub(INSTITUTION, "", text, flags=re.I)


def only_model(*items):
    """A model can invent a date or an age. It may raise a question, never an accusation."""
    return any(item.get("unseen") for item in items)


def combine(docs, member, prior_bills):
    """Merge all pages of one claim into fields, bill lines, fraud flags and open issues."""
    flags, notes = set(), []
    bills, issues = join_bills(docs)
    claimed = {lookalike(key): key for key in prior_bills}
    for key, bill in bills.items():
        issues.extend(bill["issues"])
        if first := claimed.get(lookalike(key)):
            flags.add("duplicate_bill")
            notes.append(f"Invoice already claimed under {prior_bills[first]}")
        if not bill["total"] or bill["total"].get("carried") or not bill["lines"]:
            issues.append("Incomplete invoice")
        elif mismatch(bill):
            # Failing to read a row is our problem. It must not become an accusation.
            if "Unreadable bill row" in bill["issues"]:
                issues.append("Bill rows could not all be read, so check the total")
            elif abs(float(line_sum(bill)) - bill["given_back"] - bill["total"]["amount"]) < 1:
                pass  # The rows less the printed discount make the total. An officer checks it.
            else:
                flags.add("total_mismatch")

    observations = {}
    for doc in docs:
        issues.extend(i for i in doc["issues"] if doc["kind"] != "bill")
        for key, item in doc["observations"].items():
            observations.setdefault(key, []).append(item)
    chosen = {}
    if member:
        # Prefer pages that name the insured. Another name still raises its own flag.
        named = observations.get("patient_name", [])
        same = [i for i in named if same_person(i["value"], member["MemberName"])]
        observations["patient_name"] = same or named
    for key, items in observations.items():
        if not items:
            continue
        winner = Counter(normalize(i["value"]) for i in items).most_common(1)[0][0]
        chosen[key] = next(i for i in items if normalize(i["value"]) == winner)
        if key in ("admission_date", "diagnosis") and any(
            normalize(i["value"]) != winner for i in items
        ):
            issues.append("Conflicting " + key)
        if key in (
            "admission_date",
            "discharge_date",
            "diagnosis",
            "procedure",
        ) and all(i.get("unseen") for i in items if normalize(i["value"]) == winner):
            # Only the vision model could read it, for example in handwriting.
            issues.append(f"Confirm the {key.replace('_', ' ')} on the page")
    fields = {
        key: chosen.get(key, {}).get("value")
        for key in ("patient_name", "admission_date", "discharge_date", "diagnosis")
    }
    lines = [line for bill in bills.values() for line in bill["lines"]]
    if any(line["amount"] % 1 for b in bills.values() if not adds_up_exactly(b) for line in b["lines"]):
        # Whichever reader or proof supplied the line. Repeats collapse below.
        issues.append(PAISE)
    fields["total_billed"] = float(line_sum(dict(lines=lines))) if lines else None

    admission = fields["admission_date"]
    if "Invalid calendar date" in issues:
        flags.add("impossible_dates")
    discharges = observations.get("discharge_date", [])
    if admission and discharges:
        possible = [i for i in discharges if i["value"] >= admission]
        impossible = [i for i in discharges if i["value"] < admission]
        if impossible and only_model(chosen["admission_date"], *impossible):
            issues.append("Confirm the dates, which only the model could read")
            if possible:
                chosen["discharge_date"] = possible[0]
                fields["discharge_date"] = possible[0]["value"]
        elif impossible:
            flags.add("impossible_dates")
            repair_discharge(fields, chosen, notes, possible, impossible, bills)
        elif len({i["value"] for i in possible}) > 1:
            issues.append("Conflicting discharge_date")
    if not all(fields.values()):
        issues.append("Missing clinical or billing evidence")
    if admission and fields["discharge_date"] == admission:
        issues.append("Verify day care eligibility under 1.1")

    if member:
        if fields["patient_name"] and same_person(
            fields["patient_name"], member["MemberName"]
        ):
            # Use the core spelling when the page supports the same person.
            fields["patient_name"] = member["MemberName"]
            chosen["patient_name"]["verified_by"] = "GetPolicy"
        if any(other_policy(doc, member["PolicyNumber"]) for doc in docs):
            issues.append("Check printed policy number")
        if admission and admission < max(
            member["DateOfBirth"], member["FirstPolicyStartDate"]
        ):
            if only_model(chosen["admission_date"]):
                issues.append("Confirm the dates, which only the model could read")
            else:
                flags.add("impossible_dates")
    else:
        issues.append("Core membership unavailable")
    mismatched, identity_notes = check_identity(docs, member, admission)
    if mismatched:
        flags.add("name_age_mismatch")
    return dict(
        fields=fields,
        chosen=chosen,
        clinical=" · ".join(
            item["value"]
            for key in ("diagnosis", "procedure")
            for item in observations.get(key, [])
        ),
        narrative=" · ".join(map(story, docs)),
        bill_keys=list(bills),
        lines=lines,
        rooms=[bill["room"] for bill in bills.values() if bill["room"]],
        flags=sorted(flags),
        issues=list(dict.fromkeys(issues)),
        notes=notes + identity_notes,
    )


def repair_discharge(fields, chosen, notes, possible, impossible, bills):
    """Report the date the evidence supports. The flag stays and the officer sees why."""
    printed = impossible[0]["value"]
    stays = [bill["room"] for bill in bills.values() if "days" in (bill["room"] or {})]
    if possible:
        chosen["discharge_date"] = possible[0]
        reason = "another document gives"
    elif len(stays) == 1:
        admission = date.fromisoformat(fields["admission_date"])
        chosen["discharge_date"] = dict(
            value=(admission + timedelta(days=stays[0]["days"])).isoformat(),
            page=stays[0]["page"],
            row=stays[0]["row"],
        )
        reason = f"{stays[0]['days']} billed room day(s) support"
    else:
        return
    fields["discharge_date"] = chosen["discharge_date"]["value"]
    notes.append(
        f"Page {impossible[0]['page'] + 1} prints discharge {printed}, before admission; "
        f"{reason} {fields['discharge_date']}"
    )
