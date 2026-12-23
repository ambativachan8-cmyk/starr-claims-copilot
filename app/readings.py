"""Read a page again in other ways when one reading is not enough, and let the readings vote.

The printed total is the judge: digits are repaired only when the bill then adds up exactly.
"""

import itertools
import math
import re
import statistics
from collections import Counter
from decimal import Decimal

from app.extract import (
    ANY_LABEL,
    BARE_NUMBER,
    MONEY_ROW,
    REPAIRED,
    TAX_ROW,
    has_figure,
    labelled_values,
    line_sum,
    mismatch,
    named_line,
    number,
    parse,
    read_value,
    recognised,
)
from app.vocabulary import expense

# Facts a page of each kind must yield before we trust a single reading of it.
NEEDED = {
    "bill": ("bill_number", "patient_name"),
    "discharge": ("patient_name", "admission_date", "discharge_date", "diagnosis"),
}


def confidence(doc, field):
    item = doc["observations"].get(field)
    return doc["rows"][item["row"]].get("confidence", 100) if item else 0


def name_confidence(doc):
    """How sure OCR is of the name itself. Other words on its row may be Hindi or smudged."""
    item = doc["observations"]["patient_name"]
    parts = re.findall(r"\b[A-Z][^\W\d_]{3,}", item["value"])  # not "Mrs." or an initial
    words = doc["rows"][item["row"]].get("sure", [])
    sure = [next((c for word, c in words if part in word), None) for part in parts]
    whole = confidence(doc, "patient_name")
    # One clear word proves little. A clear first name and surname are somebody's name.
    return max(whole, min(sure)) if len(sure) > 1 and None not in sure else whole


def complete(doc):
    """Nothing is left that another reading could improve."""
    return settled(doc) and recognised(doc) == len(doc["lines"])


def settled(doc):
    if not all(field in doc["observations"] for field in NEEDED[doc["kind"]]):
        return False
    if doc["kind"] != "bill":
        # A diagnosis has no checksum, so ask OCR how sure it was.
        return confidence(doc, "diagnosis") >= 88 and not doc["issues"]
    # A page that prints no subtotal can only be tested after its bill is joined.
    joined_later = doc.get("part", 1) < doc.get("pages", 1)
    joined_later = joined_later and not {"brought", "total"} & doc.keys()
    balanced = doc.get("total") and not mismatch(doc)
    return bool(doc["lines"] and not doc["issues"] and (balanced or joined_later))


def amounts(doc):
    return [line["amount"] for line in doc["lines"]] + [
        doc.get("total", {}).get("amount")
    ]


def balancing(peers):
    """ "250" was read as "258" once. If only one mix of amounts that were really read adds
    up to a total that every reading agrees on, that mix is what the page says."""
    totals = {peer[-1] for peer in peers} - {None}
    choices = [sorted(set(seen)) for seen in zip(*(peer[:-1] for peer in peers))]
    if len(totals) != 1 or math.prod(map(len, choices)) > 5000:
        return None
    total = totals.pop()
    found = [
        mix for mix in itertools.product(*choices) if abs(sum(mix) - total) < 0.005
    ]
    return found[0] if len(found) == 1 else None


def repair_digit(doc):
    """A tax invoice prints "7,925.00 - Nil - 7,925.00" and OCR read the last one as 1,925.
    Take the other figure of that row when it differs in a single digit and is the only one
    that makes the bill balance."""
    if "total" not in doc or not mismatch(doc):
        return
    due = Decimal(str(doc["total"]["amount"])) - Decimal(str(doc.get("brought", 0)))
    choices = [doc["lines"]]
    if re.match(TAX_ROW, doc["lines"][-1]["label"], re.I):
        choices.append(doc["lines"][:-1])  # the tax is already inside the rows above it
    for lines in choices:
        gap = due - line_sum(dict(lines=lines))
        found = []
        for line in lines:
            old = Decimal(str(line["amount"]))
            new = f"{old + gap:.2f}"
            alike = len(new) == len(f"{old:.2f}")
            alike = alike and sum(a != b for a, b in zip(new, f"{old:.2f}")) == 1
            text = doc["rows"][line["row"]]["text"]
            # When the row prints the difference too, that is a discount or a tax. Undoing
            # it would let a forged total through.
            if alike and has_figure(text, Decimal(new)) and not has_figure(text, abs(gap)):
                found.append((line, float(new)))
        if len(found) == 1:
            found[0][0]["amount"] = found[0][1]
            doc["lines"] = lines
            if not tax_summary(doc, lines):
                # The second reader or an officer confirms it.
                doc["issues"].append(REPAIRED)
            return


def tax_summary(doc, lines):
    """"Taxable value 40,645" and "GST 205" above a total of 40,850 print that total twice.
    Then a row that misses it was misread, and nobody has to confirm the total."""
    between = doc["rows"][lines[-1]["row"] + 1 : doc["total"]["row"]]
    money = [match for row in between if (match := MONEY_ROW.match(row["text"]))]
    parts = [number(match[2]) for match in money]
    named = any(re.search("taxable", match[1], re.I) for match in money)
    return named and len(parts) > 1 and sum(parts) == Decimal(str(doc["total"]["amount"]))


def same_rows(doc, attempts):
    """The readings that found the same rows as this one."""
    ours = amounts(doc)
    return [
        seen
        for seen in attempts
        # A row lost above and a scrap gained below keep the length and move every amount.
        if len(seen) == len(ours) and sum(a == b for a, b in zip(ours, seen)) * 2 >= len(ours)
    ]


def outvoted(doc, attempts):
    """True when most readings saw another amount in some row. One misread digit can make a bill
    match a forged total, so a sum that needs the rarer reading proves nothing by itself."""
    for ours, *seen in zip(amounts(doc)[:-1], *same_rows(doc, attempts)):
        votes = Counter(int(amount) for amount in seen)
        most = max(votes.values(), default=0)
        if most > 1 and most > votes[int(ours)]:
            return True
    return False


def vote(doc, attempts):
    """Let readings that found the same rows vote on each amount. A misread digit loses,
    and paise that differ between readings are speckle. A forged total still disagrees."""
    peers = same_rows(doc, attempts)
    proven = balancing(peers)
    if not proven and doc["lines"] and re.match(TAX_ROW, doc["lines"][-1]["label"], re.I):
        # The rows of a tax invoice often include the tax that is summed up below them.
        proven = balancing([[*peer[:-2], peer[-1]] for peer in peers])
        if proven:
            doc["lines"].pop()
    if proven:
        for line, amount in zip(doc["lines"], proven):
            line["amount"] = amount
    else:
        for index, line in enumerate(doc["lines"]):
            seen = [peer[index] for peer in peers]
            rupees = Counter(int(amount) for amount in seen).most_common(1)[0][0]
            exact = {amount for amount in seen if int(amount) == rupees}
            line["amount"] = exact.pop() if len(exact) == 1 else float(rupees)
        repair_digit(doc)
    if all(line["amount"].is_integer() for line in doc["lines"]):
        doc["issues"] = [i for i in doc["issues"] if not i.startswith("Fractional")]


def restore_row(doc, reads):
    """OCR can lose one row of a bill. When another reading of the page saw a row of exactly
    the missing amount, put it back and let an officer confirm it."""
    if "total" not in doc or not doc["lines"] or not mismatch(doc):
        return
    missing = doc["total"]["amount"] - float(line_sum(doc)) - doc.get("brought", 0)
    for read, _ in reads:
        found = [line for line in read["lines"] if line["amount"] == missing]
        found += [named_line(read, line["row"], float("inf"), missing) for line in found]
        known = [line for line in found if expense(line["label"]) != "unknown"]
        # As often as we have it already, it is no lost row and the total may be forged.
        if known and amounts(read)[:-1].count(missing) > amounts(doc)[:-1].count(missing):
            place = dict(page=doc["page"], row=doc["total"]["row"])
            doc["lines"].append(dict(label=known[0]["label"], amount=missing, **place))
            doc["issues"].append(REPAIRED)
            return


# One misread digit in any of these makes another date, another person or another bill.
EXACT = ("admission_date", "discharge_date", "dob", "age", "bill_number", "policy")


def fact_votes(field, reads):
    found = [read["observations"].get(field) for read, _ in reads]
    return Counter(item["value"] for item in found if item)


def agreed(reads):
    """Every exact fact has the same value in more than half of the readings that found it."""
    votes = [fact_votes(field, reads) for field in EXACT]
    return all(max(v.values()) * 2 > v.total() for v in votes if v)


def side_panel(rows):
    """Some bills print the patient's details in a panel beside the table. Return where to cut
    and whether the panel is on the right, or None. Three labels stacked at one left edge, each
    with its value below it, are a panel."""
    height = statistics.median(row["h"] for row in rows)
    cells = [cell for row in rows for cell in row.get("cells", [])]
    labels = [left for left, text, _ in cells if ANY_LABEL.fullmatch(text.strip(" |_"))]
    for edge in labels:
        column = [text.strip(" |_") for left, text, _ in cells if abs(left - edge) <= height]
        named = [bool(ANY_LABEL.fullmatch(text)) for text in column]
        if sum(label and not below for label, below in zip(named, named[1:])) < 3:
            continue
        if edge > max(right for *_, right in cells) / 2:
            return int(edge - height), True
        # The table beside it starts where many rows share one left edge.
        beyond = sorted(left for left, *_ in cells if left > edge + 3 * height)
        for left in beyond:
            if sum(0 <= other - left <= height for other in beyond) > 3:
                return int(left - height / 2), False
    return None


def read_beside_panel(jpeg, cut, on_the_right):
    """Rows of a panel and a table do not line up, so OCR mixes them. Read each part alone,
    the table first."""
    from app.pages import read_sides

    left, right = read_sides(jpeg, cut)
    table, panel = (left, right) if on_the_right else (right, left)
    return table + [dict(row, panel=True) for row in panel]


def heading_number(jpeg):
    """A tall hospital name on the left makes OCR lose the small lines on its right, where the
    bill number stands. Read that corner alone. A smudged row is no use."""
    from app.pages import read_corner

    for row in read_corner(jpeg):
        text = row["text"].strip(" |")
        bare = re.fullmatch(BARE_NUMBER, text)
        found = dict(labelled_values(text)).get("bill_number", "")
        value = bare[1] if bare else read_value("bill_number", found)
        if value and row["confidence"] >= 80:
            return value, row
    return None


def other_readings(image, page, doc, jpeg):
    """Read the page in other ways. Erasing ruled lines helps boxed forms but can thin blurred
    letters. Unerased dots can read as extra rows, so that reading must be complete by itself."""
    import cv2

    from app.pages import read_page

    if doc["kind"] == "bill" and (panel := side_panel(doc["rows"])):
        yield parse(read_beside_panel(jpeg, *panel), page), jpeg, True
    for scale, erase in (
        (0.86, True),
        (1.0, False),
        (0.74, True),
        (1.24, True),
        (0.94, True),
        (0.68, True),
        (0.86, False),
    ):
        rows, jpeg = read_page(cv2.resize(image, None, fx=scale, fy=scale), erase)
        yield parse(rows, page), jpeg, erase


def read_document(image, page):
    """Read once. Read again in other ways only when a needed fact is missing, the bill does
    not add up or two readings disagree. A forged total never adds up, so it survives."""
    from app.pages import read_page

    rows, jpeg = read_page(image)
    doc = parse(rows, page)
    if doc["kind"] not in NEEDED or complete(doc):
        return doc, jpeg
    reads = [(doc, jpeg)]
    for again, picture, erased in other_readings(image, page, doc, jpeg):
        if again["kind"] != doc["kind"] or not (erased or complete(again)):
            continue
        reads.append((again, picture))
        if complete(again) and agreed(reads):
            break
    attempts = [amounts(read) for read, _ in reads]
    if not complete(reads[-1][0]):
        # Nothing was perfect. Prefer a bill that adds up once its readings have voted.
        # Otherwise prefer the reading that lost the fewest rows and found most facts.
        for read, _ in reads:
            vote(read, attempts)
        reads.sort(
            key=lambda read: (
                settled(read[0]),
                # Rows that add up to the printed total were read well, whatever else is missing.
                len(read[0]["lines"]) > 2 and "total" in read[0] and not mismatch(read[0]),
                recognised(read[0]),
                "total" in read[0],
                len(read[0]["lines"]),
                not read[0]["issues"],
                len(read[0]["observations"]),
                confidence(read[0], "diagnosis"),
            )
        )
    doc, jpeg = reads[-1]
    for field, item in doc["observations"].items():
        if field in EXACT:
            votes = fact_votes(field, reads)
            item["value"] = max(votes, key=lambda value: (votes[value], value == item["value"]))
    if doc["kind"] == "bill":
        doc["reads"] = attempts
        if outvoted(doc, attempts) and REPAIRED not in doc["issues"]:
            doc["issues"].append(REPAIRED)
        restore_row(doc, reads)
        if "bill_number" not in doc["observations"] and (found := heading_number(jpeg)):
            value, row = found
            doc["rows"].append(row)
            place = dict(page=page, row=len(doc["rows"]) - 1)
            doc["observations"]["bill_number"] = dict(value=value, **place)
    # What OCR saw at the other sizes still counts as seen when a model reads the page.
    others = [read["rows"] for read, _ in reads if read is not doc]
    doc["elsewhere"] = [row["text"] for rows in others for row in rows]
    return doc, jpeg
