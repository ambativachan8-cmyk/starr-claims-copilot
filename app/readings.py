"""Two independent readers look at every page, and only what both read alike is trusted.

Tesseract and RapidOCR find and read text in different ways, so they do not make the same
mistake. Each reads the same straightened picture. A value that the other reader does not print
at the same height of the page is marked "alone": it may raise a question, but it never pays,
rejects or accuses.
"""

import re
from difflib import SequenceMatcher

from app.extract import (
    AMOUNT,
    DATE,
    IMPOSSIBLE,
    PAISE,
    UNREADABLE,
    figures,
    has_figure,
    mismatch,
    normalize,
    parse,
    parse_date,
    recognised,
)
from app.pages import contrast, read_again, read_page
from app.vocabulary import expense

# Facts a page of each kind should yield.
NEEDED = {
    "bill": ("bill_number", "patient_name"),
    "discharge": ("patient_name", "admission_date", "discharge_date", "diagnosis"),
}
# One wrong letter or digit in any of these makes another person, another day or another bill.
EXACT = ("patient_name", "age", "bill_number", "policy", "insured_sum")
DATES = ("admission_date", "discharge_date", "dob")


def amounts(doc):
    return [line["amount"] for line in doc["lines"]] + [
        doc.get("total", {}).get("amount")
    ]


def settled(doc):
    """The page gave everything that a page of its kind should, and a bill adds up."""
    if not all(field in doc["observations"] for field in NEEDED.get(doc["kind"], ())):
        return False
    if doc["kind"] != "bill":
        return not doc["issues"]
    # A page that prints no subtotal can only be tested after its bill is joined.
    joined_later = doc.get("part", 1) < doc.get("pages", 1)
    joined_later = joined_later and not {"brought", "total"} & doc.keys()
    balanced = doc.get("total") and not mismatch(doc)
    return bool(doc["lines"] and not doc["issues"] and (balanced or joined_later))


def quality(doc):
    """Which reading of a page to show the officer. It never decides what is true."""
    return (
        doc["kind"] in NEEDED,
        settled(doc),
        # Rows that add up to the printed total were read well, whatever else is missing.
        len(doc["lines"]) > 2 and "total" in doc and not mismatch(doc),
        recognised(doc),
        "total" in doc,
        len(doc["lines"]),
        not doc["issues"],
        len(doc["observations"]),
    )


def unclear(what, item):
    """The question to the officer: which field, on which page, and what to ask for."""
    return (
        f"{what} on page {item['page'] + 1} is not clear enough to trust. "
        "Ask for a clearer photo of that page"
    )


def lookalike(serial):
    """Text with the letters, digits and strokes that a scan confuses made equal."""
    return serial.translate(str.maketrans("oil[|sbzgq", "0111158269"))


def beside(rows, row):
    """What the other reader printed at the height of this row."""
    top, bottom = row["y"], row["y"] + row["h"]
    return " ".join(
        other["text"]
        for other in rows
        if min(bottom, other["y"] + other["h"]) - max(top, other["y"])
        > 0.4 * min(row["h"], other["h"])
    )


def has_date(text, iso):
    for found in re.findall(DATE, text, re.I):
        try:
            if parse_date(found) == iso:
                return True
        except ValueError:
            continue
    return False


def same_words(value, text):
    """Whether the other reader printed this wording. It may lose a space, or one letter of a
    long word."""
    if normalize(value) in normalize(text):
        return True
    value, text = lookalike(value.casefold()), lookalike(text.casefold())
    if normalize(value) in normalize(text):
        return True
    wanted, seen = re.findall(r"\w+", value), re.findall(r"\w+", text)
    return bool(wanted) and all(
        word in seen
        or len(word) > 4
        and any(SequenceMatcher(None, word, o).ratio() >= 1 - 1 / len(word) for o in seen)
        for word in wanted
    )


def same_rupees(item, text):
    """Whether the other reader printed this amount. A speck can look like paise, so where only
    the paise differ the lower reading stands."""
    text = text + " | " + re.sub(r"(?<=\d) ?([,.]) ?(?=\d)", r"\1", text)
    if has_figure(text, item["amount"]):
        return True
    near = [float(found) for found in figures(text) if int(found) == int(item["amount"])]
    if near:
        item["amount"] = min(item["amount"], *near)
    return bool(near)


def printed(field, value, text):
    """Whether this text prints the value of a field."""
    if field in DATES:
        return has_date(text, value)
    if field not in EXACT:
        return same_words(value, text)
    # Whole, so that "Sunita Pilla" is not found in "Sunita Pillai". Spaces do not count.
    letters = r"\W*".join(lookalike(normalize(value)))
    return bool(re.search(rf"(?<![^\W_]){letters}(?![^\W_])", lookalike(text.casefold())))


def same_charge(line, text):
    """The other reader has the same amount, and no other kind of expense beside it. A garbled
    name is never by chance the name of an expense, so the reader that knows it is right."""
    ours, theirs = expense(line["label"]), expense(text)
    if ours == "unknown" != theirs:
        line["label"] = re.sub(rf"[\s|]*{AMOUNT}[\s|]*$", "", text).strip()
    named = "unknown" in (ours, theirs) and ours != theirs
    named = named or ours == theirs != "unknown" or same_words(line["label"], text)
    return named and same_rupees(line, text)


def compare(doc, other):
    """Mark in doc everything that the other reading of the page does not print as well."""

    def text_at(item):
        return beside(other["rows"], doc["rows"][item["row"]])

    for field, item in other["observations"].items():
        if field not in doc["observations"]:
            # Only the other reader found the label. Its row comes along as the evidence.
            doc["rows"].append(other["rows"][item["row"]])
            doc["observations"][field] = item | dict(row=len(doc["rows"]) - 1)
            text = beside(doc["rows"][:-1], doc["rows"][-1])
            item = doc["observations"][field]
            item["alone"] = not printed(field, item["value"], text)
    ours = [i for i in doc["observations"].items() if "alone" not in i[1]]
    for field, item in ours:
        item["alone"] = not printed(field, item["value"], text_at(item))
        theirs = other["observations"].get(field, item)["value"]
        item["other"] = theirs
        whole = rf"(?<!\S){re.escape(str(theirs))}(?!\S)"
        if item["alone"] and re.search(whole, doc["rows"][item["row"]]["text"], re.I):
            item.update(value=theirs, alone=False)  # Ours ran on into a scrap of dirt.
    for line in doc["lines"]:
        line["alone"] = not same_charge(line, text_at(line))
    if "total" in doc:
        doc["total"]["alone"] = not same_rupees(doc["total"], text_at(doc["total"]))
    dropped = {IMPOSSIBLE} - {*other["issues"]}  # One reader alone accuses nobody.
    if not any(line["amount"] % 1 for line in doc["lines"]):
        dropped.add(PAISE)
    doc["issues"] = [issue for issue in doc["issues"] if issue not in dropped]
    if "times" in other:
        doc["times"] = list(dict.fromkeys([*doc.get("times", []), *other["times"]]))
    if doc["kind"] == "bill":
        doc["reads"] = [amounts(doc), amounts(other)]
        lost = sorted(amounts(doc)[:-1]) != sorted(amounts(other)[:-1])
        if lost and (mismatch(doc) or "total" not in doc) and UNREADABLE not in doc["issues"]:
            # One of the readers lost a row. That must not look like a forged total.
            doc["issues"].append(UNREADABLE)


def unread(doc, other, image):
    """Neither reader found a fact, they agree on next to no word, and yet the page is not blank.
    It may be a bill, so it must not be passed over in silence."""
    if doc["observations"] or doc["lines"]:
        return False
    ours, theirs = (
        {w for row in read["rows"] for w in re.findall(r"[a-z]{3,}|\d{3,}", row["text"].casefold())}
        for read in (doc, other)
    )
    alike = len(ours & theirs)
    return alike < 3 and alike * 2 < max(len(ours), len(theirs), 1) and contrast(image) > 2.5


def read_document(image, page):
    """Both readings of one page: the better one, marked where the other does not agree."""
    rows, jpeg = read_page(image)
    first, second = parse(rows, page), parse(read_again(jpeg), page)
    doc, other = (second, first) if quality(second) > quality(first) else (first, second)
    compare(doc, other)
    doc["unread"] = unread(doc, other, image)
    # The vision model may confirm what only this reader saw.
    doc["elsewhere"] = [row["text"] for row in other["rows"]]
    return doc, jpeg
