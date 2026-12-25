"""Join the pages of one claim: count each bill once, check who the papers belong to, and
pick the facts that the rules will use. Conflicts become issues for an officer."""

import re
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from difflib import SequenceMatcher

from dateutil.relativedelta import relativedelta

from app.cover import without_denials
from app.extract import (
    PAISE,
    UNREADABLE,
    adds_up_exactly,
    line_sum,
    mismatch,
    normalize,
)
from app.readings import amounts, confidence, name_confidence
from app.rulebook import rules_on
from app.vocabulary import (
    DAY_CARE,
    HOSPITAL,
    INSTITUTION,
    NOT_DAY_CARE,
    SUMMARY_TITLE,
    expense,
)

NO_OPERATION = r"\W*(?:medical|conservative) (?:management|treatment|care)\W*"
# The title of a running bill, not "Less: already paid against interim bill INT/2290".
INTERIM = (
    r"^(?!.*\b(?:less|paid|against|includ\w+)\b).*"
    r"\b(?:interim|running|provisional) (?:hospital |ipd? )?bill\b"
)
INCLUDES_INTERIM = (
    r"includ\w+ (?:all )?(?:the )?(?:amounts?|charges|items)\b.{0,30}\b(?:interim|running) bill"
)
NO_SUCH_DAY = r"\b(?:3[01][-/. ]+feb|31[-/. ]+(?:apr|jun|sep|nov))[a-z]*[-/., ]+20\d\d"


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


def page_text(doc):
    return " ".join(row["text"] for row in doc["rows"])


def drop_interim(bills, notes):
    """A hospital may send the running bill and then the final one, which charges it all again.
    Leave the first out when the papers say so and its money is inside the final bill, kind by
    kind. Otherwise an officer decides, because adding the two may pay for the same days twice."""
    interim = [key for key, bill in bills.items() if bill["interim"]]
    others = [bill for bill in bills.values() if not bill["interim"]]
    if not interim or len(bills) == 1:
        return []
    included = [bill for bill in others if re.search(INCLUDES_INTERIM, bill["text"], re.I)]
    for key in interim:
        early, inside = by_expense(bills[key]), []
        for final in others:
            told = re.search("interim|running bill", final["text"], re.I)
            told = told or re.search("final bill", bills[key]["text"], re.I)
            whole = by_expense(final)
            if told and early and all(whole[kind] >= early[kind] for kind in early):
                inside.append(final)
        inside = inside or included
        if len(inside) != 1:
            return ["Check whether the final bill already contains the interim bill"]
        bills[key].update(lines=[], room=None, issues=[], contained=True)
        notes.append(f"The interim bill on page {bills[key]['first'] + 1} is inside the final bill")
    return []


def charged_twice(bills):
    """"Pharmacy 6,000" on the hospital's bill and a pharmacy memo of 6,000 may be the same money,
    and so may two memos that make 6,000 together. Paying both may pay twice, so an officer decides."""
    whole = [bill for bill in bills.values() if bill["total"] and not bill.get("contained")]
    for bill in whole:
        rest = [other["total"]["amount"] for other in whole if other is not bill]
        if len(bill["lines"]) > 1 and any(x["amount"] in [*rest, sum(rest)] for x in bill["lines"]):
            return [f"Check whether the bill on page {bill['first'] + 1} includes the other bill"]
    return []


def by_expense(bill):
    money = Counter()
    for line in bill["lines"]:
        money[expense(line["label"])] += line["amount"]
    return money


def no_such_day(docs):
    """Where the papers print a day that no calendar has, such as 31 Nov 2026. One print may be
    our misreading, so it must appear twice."""
    found = [
        dict(value=match[0], page=doc["page"], row=index)
        for doc in docs
        for index, row in enumerate(doc["rows"])
        for match in re.finditer(NO_SUCH_DAY, row["text"], re.I)
    ]
    return found if len(found) > 1 else []


def drop_invoice_dates(docs):
    """An implant supplier prints one date, and the model reads it as admission and discharge.
    Ignore it when it falls inside the stay that the summary and another bill both print."""

    def stay(doc):
        seen = doc["observations"]
        return tuple(seen.get(key, {}).get("value") for key in ("admission_date", "discharge_date"))

    bills = [doc for doc in docs if doc["kind"] == "bill"]
    agreed = {stay(d) for d in docs if d["kind"] == "discharge"} & {stay(b) for b in bills}
    if len(agreed) != 1 or None in (whole := agreed.pop()):
        return
    for bill in bills:
        first, last = stay(bill)
        if first and first == last and stay(bill) != whole and whole[0] <= first <= whole[1]:
            del bill["observations"]["admission_date"], bill["observations"]["discharge_date"]


def drop_summary(docs):
    """Page 1 of a long bill may give one sum per department and the next pages every item.
    When both add up to the same total they are the same money, so keep the items."""
    bills = [doc for doc in docs if doc["kind"] == "bill"]
    for head in bills:
        file = head.get("file")
        rest = [d for d in bills if d["page"] > head["page"] and file and d.get("file") == file]
        total = Decimal(str((head.get("total") or {}).get("amount", 0)))
        if not adds_up_exactly(head):
            continue
        ends = [Decimal(str(d["total"]["amount"])) for d in rest if d.get("total")]
        if ends in ([], [total]) and sum(map(line_sum, rest)) == total:
            head.update(lines=[], issues=[], copy_of=rest[0]["page"])
            printed = head.pop("total")
            if not ends:
                rest[-1]["total"] = printed
            head.pop("room", None)
            if serial := head["observations"].get("bill_number"):
                for doc in rest:
                    doc["observations"].setdefault("bill_number", serial)
            for doc in rest:
                doc["proven"] = True  # page 1 confirms the sum, so no amount is in doubt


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
                text=page_text(doc),
                interim=any(re.search(INTERIM, row["text"], re.I) for row in doc["rows"][:8]),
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
            bill["text"] += page_text(doc)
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


def misread_age(doc, real):
    """A smudged or handwritten 4 for a 1. The digits that pens confuse are 1, 4 and 7, 3 and
    8, and 5 and 6."""
    age, real = doc["observations"]["age"]["value"], str(real)
    wrong = [{a, b} for a, b in zip(age, real) if a != b]
    alike = len(wrong) == 1 and any(wrong[0] <= set(pen) for pen in ("147", "38", "56"))
    return len(age) == len(real) and alike and confidence(doc, "age") < 90


def check_identity(docs, member, admission):
    """Compare every page with the core record. Return a flag, notes on weak evidence and
    questions for an officer."""
    mismatched, notes, issues = False, [], []
    aged = [
        doc
        for doc in docs
        if "age" in doc["observations"] and not doc["observations"]["age"].get("unseen")
    ]
    ages = [int(doc["observations"]["age"]["value"]) for doc in aged]
    if member and admission:
        born = date.fromisoformat(member["DateOfBirth"])
        real = relativedelta(date.fromisoformat(admission), born).years
        if real in ages:
            # Another page prints the right age, so a likely slip of the pen accuses nobody.
            for doc in [doc for doc in aged if misread_age(doc, real)]:
                ages.remove(int(doc["observations"]["age"]["value"]))
                issues.append("Confirm the age on the page")
                notes.append(f"Page {doc['page'] + 1}: the age may be a misread {real}")
        ages.append(real)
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
        return mismatched, notes, issues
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
    return mismatched, notes, issues


def story(doc):
    """What a discharge summary says about the patient. "City Hospital & Trauma Centre" is
    a letterhead, not an accident, so start at the first patient detail."""
    if doc["kind"] != "discharge":
        return ""
    start = min((item["row"] for item in doc["observations"].values()), default=0)
    text = " · ".join(row["text"] for row in doc["rows"][start:])
    return re.sub(INSTITUTION, "", text, flags=re.I)


def says_day_care(doc):
    """Whether this discharge summary calls the treatment day care. "Not a day care case" does
    not count."""
    if doc["kind"] != "discharge":
        return False
    read = [str(item["value"]) for item in doc["observations"].values()]
    text = " · ".join([row["text"] for row in doc["rows"]] + read)
    return bool(re.search(DAY_CARE, re.sub(NOT_DAY_CARE, " ", text, flags=re.I), re.I))


def hospital_name(docs):
    """The letterhead that most bills and discharge summaries share, or None."""
    names = {}
    for doc in docs:
        if doc["kind"] not in ("bill", "discharge"):
            continue
        for row in doc["rows"][:6]:
            words = " ".join(re.findall(r"[\w&.'-]+", row["text"])).strip(" .-")
            title = re.search(rf"bill|invoice|{SUMMARY_TITLE}", words, re.I)
            if re.search(HOSPITAL, words, re.I) and " " in words and ":" not in row["text"] and not title:
                names.setdefault(normalize(words), []).append(words)
                break
    return max(names.values(), key=len)[0] if names else None


def same_illness(first, second):
    """The bill often names the illness in fewer words than the doctor. "Fibroid uterus" is
    all in "Multiple fibroids of uterus". The other knee, or "no fibroid", is not the same,
    and one letter parts hypotension from hypertension, so every word must match.
    The rules look for waiting periods and exclusions in both wordings anyway."""

    def words(text):
        found = re.findall(r"\w+", text.casefold())
        return {word.removesuffix("s") for word in found} - {"of", "the", "with", "and", "in"}

    short, long = sorted((first, second), key=lambda text: len(words(text)))
    return bool(words(short)) and words(short) <= words(without_denials(long))


def only_model(*items):
    """A model can invent a date or an age. It may raise a question, never an accusation."""
    return any(item.get("unseen") for item in items)


def combine(docs, member, prior_bills):
    """Merge all pages of one claim into fields, bill lines, fraud flags and open issues."""
    flags, notes = set(), []
    drop_summary(docs)
    bills, issues = join_bills(docs)
    issues += drop_interim(bills, notes)
    issues += charged_twice(bills)
    claimed = {lookalike(key): key for key in prior_bills}
    for key, bill in bills.items():
        issues.extend(bill["issues"])
        if first := claimed.get(lookalike(key)):
            flags.add("duplicate_bill")
            notes.append(f"Invoice already claimed under {prior_bills[first]}")
        if bill.get("contained"):
            continue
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

    drop_invoice_dates(docs)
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
        others = [i["value"] for i in items if normalize(i["value"]) != winner]
        if key == "admission_date" and others or key == "diagnosis" and any(
            not same_illness(chosen[key]["value"], other) for other in others
        ):
            issues.append("Conflicting " + key)
        if key in (
            "admission_date",
            "discharge_date",
            "diagnosis",
            "procedure",
        ) and all(i.get("unseen") for i in items if normalize(i["value"]) == winner):
            if key == "procedure" and re.fullmatch(NO_OPERATION, chosen[key]["value"], re.I):
                continue  # No clause turns on it.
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
    never = no_such_day(docs)
    if never or "Invalid calendar date" in issues:
        flags.add("impossible_dates")
    if never and admission and not fields["discharge_date"]:
        repair_discharge(fields, chosen, notes, [], never, bills, "a day that does not exist")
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
    if admission and fields["discharge_date"] == admission and not rules_on(admission).day_care:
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
    mismatched, identity_notes, doubts = check_identity(docs, member, admission)
    issues += doubts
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
        says_day_care=any(map(says_day_care, docs)),
        times=[time for doc in docs for time in doc.get("times", [])],
        hospital=hospital_name(docs),
        bill_keys=list(bills),
        lines=lines,
        rooms=[bill["room"] for bill in bills.values() if bill["room"]],
        flags=sorted(flags),
        issues=list(dict.fromkeys(issues)),
        notes=notes + identity_notes,
    )


def repair_discharge(
    fields, chosen, notes, possible, impossible, bills, wrong="before admission"
):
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
        f"Page {impossible[0]['page'] + 1} prints discharge {printed}, {wrong}; "
        f"{reason} {fields['discharge_date']}"
    )
