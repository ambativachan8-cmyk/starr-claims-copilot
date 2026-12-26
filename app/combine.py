"""Join the pages of one claim: count each bill once, check who the papers belong to, and
pick the facts that the rules will use. Conflicts become issues for an officer."""

import re
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal

from dateutil.relativedelta import relativedelta

from app.cover import without_denials
from app.extract import (
    IMPOSSIBLE,
    PAISE,
    UNREADABLE,
    adds_up_exactly,
    line_sum,
    mismatch,
    normalize,
)
from app.readings import amounts, lookalike, unclear
from app.rulebook import rules_on
from app.vocabulary import (
    DAY_CARE,
    HOSPITAL,
    INSTITUTION,
    NOT_DAY_CARE,
    SUMMARY_TITLE,
    expense,
)

# How the questions about money begin. The desk then says that the amount is not confirmed.
AMOUNT, TOTAL = "The bill amount", "The bill total"
STAY = ("admission_date", "discharge_date")
# Kept beside the bill numbers of a claim: its policy and day of admission.
STAY_KEY = "stay "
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
        if "elsewhere" not in doc or normalize(match[0]) in normalize(" ".join(doc["elsewhere"]))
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


def drop_slips(docs):
    """A pharmacy slip may quote the bill's own number and list what one row of it charged. That
    money is counted already. A slip with gloves or an unknown item stays, for an officer."""
    bills = [doc for doc in docs if doc["kind"] == "bill" and "bill_number" in doc["observations"]]
    for slip in bills:
        number, total = slip["observations"]["bill_number"], slip.get("total")
        if not total or not adds_up_exactly(slip) or one_reader(number, total, *slip["lines"]):
            continue
        if any(expense(line["label"]) != "covered" for line in slip["lines"]):
            continue
        for bill in bills:
            theirs = bill["observations"]["bill_number"]
            if bill is slip or normalize(theirs["value"]) != normalize(number["value"]):
                continue
            if len(bill["lines"]) > 1 and any(
                line["amount"] == total["amount"]
                and expense(line["label"]) == "covered"
                and not one_reader(line, theirs)
                for line in bill["lines"]
            ):
                slip.update(lines=[], issues=[], copy_of=bill["page"])
                del slip["total"]
                break


def join_bills(docs):
    """Count each invoice once: drop repeated pages, append continuation pages."""
    bills, issues = {}, []
    for doc in docs:
        if doc["kind"] != "bill":
            continue
        serial = normalize(doc["observations"].get("bill_number", {}).get("value", ""))
        if serial.isdigit():
            # Bare serial numbers repeat across hospitals. Scope them to the letterhead, which may
            # stand below a line such as "DUPLICATE COPY".
            serial = normalize(hospital_name([doc]) or doc["rows"][0]["text"]) + serial
        unfinished = [
            key
            for key, bill in bills.items()
            if not bill["total"] or bill["total"].get("carried")
        ]
        if serial not in bills and doc.get("part", 1) > 1 and len(unfinished) == 1:
            # "Sheet 2 of 2" belongs to the only unfinished bill, whatever its number says.
            serial = unfinished[0]
        if (doc["observations"].get("bill_number") or {}).get("alone"):
            issues.append(unclear("The bill number", doc["observations"]["bill_number"]))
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
        if bill and not one_reader(doc["observations"].get("bill_number", {"alone": True})):
            bill["doubtful"] = False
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
                doubtful=one_reader(doc["observations"].get("bill_number", {})),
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


def spelling(word):
    """Common ways to write one Indian name in English: Sunitha, Laxmi, Deepak, Chowdhury."""
    word = re.sub(r"ksh|x", "ks", re.sub(r"[^a-z]", "", word.casefold()))
    word = word.replace("ee", "i").replace("oo", "u").replace("w", "v")
    word = re.sub(r"(?<=[bcdgkpt])h|(?<=ks)h", "", word)
    word = re.sub(r"(?<=a)[uv]h?(?=a)", "v", word)  # Chauhan, Chavhan and Chavan.
    word = word.replace("rn", "m")
    # OCR cannot tell a capital I from a small l, as in Iyer, or "rn" from "m", as in Kulkarni.
    return re.sub(r"(.)\1+", r"\1", re.sub(r"^l", "i", word))


def same_person(name, registered):
    """Every registered name part must appear, allowing initials and other spellings. Two readers
    saw the same letters, so "Anita" on the page is not a misread Sunita."""
    if lookalike(normalize(name)) == lookalike(normalize(registered)):
        return True
    parts = name.casefold().replace(".", " ").split()
    for wanted in registered.casefold().replace(".", " ").split():
        same = [
            part
            for part in parts
            if spelling(part) == spelling(wanted)
            # "K" and "Kr." both stand for Kumar.
            or (len(part) < 4 and re.match(".*".join(map(re.escape, part)), wanted))
        ]
        if not same:
            return False
        parts.remove(same[0])
    return True


def one_letter_off(name, registered):
    first, second = normalize(name), normalize(registered)
    wrong = sum(a != b for a, b in zip(first, second))
    return len(first) == len(second) and wrong == 1


def other_policy(doc, expected):
    """A clearly printed different number is evidence. A smudged one is not."""
    item = doc["observations"].get("policy")
    if not item or normalize(item["value"]) == normalize(expected):
        return False
    shape = [
        re.sub(r"\d", "9", re.sub(r"[a-z]", "A", normalize(v)))
        for v in (item["value"], expected)
    ]
    return shape[0] == shape[1] or not item.get("alone")


def check_identity(docs, member, admission):
    """Compare every page with the core record. Return a flag and questions for an officer."""
    mismatched, issues = False, []
    aged = [doc["observations"]["age"] for doc in docs if "age" in doc["observations"]]
    ages = [int(item["value"]) for item in aged if not item.get("alone")]
    if member and admission:
        born = date.fromisoformat(member["DateOfBirth"])
        real = relativedelta(date.fromisoformat(admission), born).years
        for item in aged:
            if item.get("alone") and abs(int(item["value"]) - real) > 1:
                issues.append(unclear("The age", item))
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
        return mismatched, issues
    reference = member["MemberName"] if member else names[0][1]["value"]
    for doc, item in names:
        if same_person(item["value"], reference):
            continue
        if same_person(item.get("other", ""), reference) and not item.get("alone"):
            issues.append(unclear("The patient name", item))  # One reader lost half of the name.
        elif item.get("alone"):
            if same_person(item.get("other", ""), reference):
                continue  # One reader and the core's record give the same name.
            # "ACE SEY" on a smudged page is our failure to read, not another person.
            issues.append(unclear("The patient name", item))
        elif one_letter_off(item["value"], reference) and any(
            same_person(other["value"], reference) for _, other in names if not other.get("alone")
        ):
            # "Calitha" on one page among pages of Lalitha is more likely a pen than a person.
            issues.append(f"Page {doc['page'] + 1} names {item['value']}. Check who that is")
        else:
            mismatched = True
    for doc in docs:
        item = doc["observations"].get("dob", {})
        born = item.get("value")
        # A birth date after admission is a misread label, not another person.
        if member and born and (not admission or born < admission):
            if item.get("alone"):
                continue
            mismatched |= born != member["DateOfBirth"]
    return mismatched, issues


def story(doc):
    """What a discharge summary says about the patient. "City Hospital & Trauma Centre" is
    a letterhead, not an accident, so start at the first patient detail."""
    if doc["kind"] != "discharge":
        return ""
    start = min((item["row"] for item in doc["observations"].values()), default=0)
    text = " · ".join(row["text"] for row in doc["rows"][start:])
    return re.sub(INSTITUTION, "", text, flags=re.I)


def says_day_care(doc):
    """Whether this discharge summary calls the treatment day care, for each reader. "Not a day
    care case" does not count."""
    if doc["kind"] != "discharge":
        return [False]
    read = [str(item["value"]) for item in doc["observations"].values()]
    texts = [[row["text"] for row in doc["rows"]] + read]
    if "elsewhere" in doc:
        texts.append(doc["elsewhere"])
    texts = [re.sub(NOT_DAY_CARE, " ", " · ".join(text), flags=re.I) for text in texts]
    return [bool(re.search(DAY_CARE, text, re.I)) for text in texts]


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


def same_stay(owner):
    return (
        f"This stay was already claimed under {owner} with another bill number. "
        "Check that nothing is paid twice"
    )


def one_reader(*items):
    """What a single reader saw may raise a question, never an accusation."""
    return any(item.get("alone") for item in items)


def combine(docs, member, prior_bills):
    """Merge all pages of one claim into fields, bill lines, fraud flags and open issues."""
    flags, notes = set(), []
    drop_summary(docs)
    drop_slips(docs)
    bills, issues = join_bills(docs)
    issues += drop_interim(bills, notes)
    issues += charged_twice(bills)
    claimed = {lookalike(key): key for key in prior_bills}
    for key, bill in bills.items():
        issues.extend(bill["issues"])
        for page in sorted({line["page"] for line in bill["lines"] if line.get("alone")}):
            lines = [line for line in bill["lines"] if line.get("alone") and line["page"] == page]
            names = ", ".join(dict.fromkeys(line["label"] or "one row" for line in lines))
            issues.append(unclear(f"{AMOUNT} for {names}", lines[0]))
        if (bill["total"] or {}).get("alone"):
            issues.append(unclear(TOTAL, bill["total"]))
        first = claimed.get(lookalike(key))
        if first and bill["doubtful"]:
            issues.append(f"Check the bill number. It may be claimed already under {prior_bills[first]}")
        elif first:
            flags.add("duplicate_bill")
            notes.append(f"Invoice already claimed under {prior_bills[first]}")
        if bill.get("contained"):
            continue
        if not bill["total"] or bill["total"].get("carried") or not bill["lines"]:
            # Without its total nothing proves that we have every row.
            where = f"The bill total was not found from page {bill['first'] + 1} on"
            issues.append(f"{where}. Ask for the page that prints it")
        elif mismatch(bill):
            # Failing to read a row is our problem. It must not become an accusation.
            if "Unreadable bill row" in bill["issues"]:
                issues.append("Bill rows could not all be read, so check the total")
            elif one_reader(bill["total"], *bill["lines"]):
                pass  # Already a question above. One reader alone accuses nobody.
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
    for key, items in observations.items():
        # What both readers read alike on one page outranks what one of them read on another.
        observations[key] = [item for item in items if not item.get("alone")] or items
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
        if key in ("patient_name", *STAY, "diagnosis", "procedure") and chosen[key].get("alone"):
            if key == "procedure" and re.fullmatch(NO_OPERATION, chosen[key]["value"], re.I):
                continue  # No clause turns on it.
            # One reader or the vision model saw it, for example in handwriting. Nobody else did.
            issues.append(unclear(f"The {key.replace('_', ' ')}", chosen[key]))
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
    if never or IMPOSSIBLE in issues:
        flags.add("impossible_dates")
    if never and admission and not fields["discharge_date"]:
        repair_discharge(fields, chosen, notes, [], never, bills, "a day that does not exist")
    discharges = observations.get("discharge_date", [])
    if admission and discharges:
        possible = [i for i in discharges if i["value"] >= admission]
        impossible = [i for i in discharges if i["value"] < admission]
        if impossible and one_reader(chosen["admission_date"], *impossible):
            issues.append("Confirm the dates, which only one reader saw")
            if possible:
                chosen["discharge_date"] = possible[0]
                fields["discharge_date"] = possible[0]["value"]
        elif impossible:
            flags.add("impossible_dates")
            repair_discharge(fields, chosen, notes, possible, impossible, bills)
        elif len({i["value"] for i in possible}) > 1:
            issues.append("Conflicting discharge_date")
    if not all(fields.values()):
        lost = [name.replace("_", " ") for name, value in fields.items() if not value]
        issues.append(f"Could not find the {', '.join(lost)}. Ask for the page that prints it")
    if admission and fields["discharge_date"] == admission and not rules_on(admission).day_care:
        issues.append("Verify day care eligibility under 1.1")

    told = [says_day_care(doc) for doc in docs]
    day_care = [all(readers) for readers in told]
    if admission and rules_on(admission).day_care and not any(day_care) and any(map(any, told)):
        issues.append("Check whether this is day care. Only one reader saw the words")

    bill_keys = list(bills)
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
            if one_reader(chosen["admission_date"]):
                issues.append("Confirm the dates, which only one reader saw")
            else:
                flags.add("impossible_dates")
        if admission:
            # A new bill number on the same stay may be a corrected bill or a second payment.
            stay = f"{STAY_KEY}{normalize(member['PolicyNumber'])} {admission}"
            bill_keys.append(stay)
            if stay in prior_bills and "duplicate_bill" not in flags:
                issues.append(same_stay(prior_bills[stay]))
    else:
        issues.append("Core membership unavailable")
    mismatched, doubts = check_identity(docs, member, admission)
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
        says_day_care=any(day_care),
        times=[time for doc in docs for time in doc.get("times", [])],
        clocks=[doc["clocks"] for doc in docs if "clocks" in doc],
        hospital=hospital_name(docs),
        bill_keys=bill_keys,
        lines=lines,
        rooms=[bill["room"] for bill in bills.values() if bill["room"]],
        flags=sorted(flags),
        issues=list(dict.fromkeys(issues)),
        notes=notes,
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
