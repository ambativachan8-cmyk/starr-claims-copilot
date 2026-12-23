"""Turn OCR rows into observations. Each one keeps its page and row, so an officer can
check it. Conflicting evidence is kept, never silently resolved.

Three ideas make this independent of any one hospital's layout:
1. A label can sit anywhere in a row, and the next label ends its value.
2. On a bill row the last number is the amount, whatever columns come before it.
3. The printed total is a checksum. It tells us whether we read the bill correctly.
"""

import itertools
import math
import re
import statistics
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
from difflib import SequenceMatcher

from dateutil.relativedelta import relativedelta

from app.vocabulary import (
    DEDUCTION,
    ICU,
    INSTITUTION,
    LABELS,
    NO_COLON_NEEDED,
    NOT_AN_ILLNESS,
    OTHER_LABELS,
    PAGE_KINDS,
    REDUCTION,
    SHORT_DIAGNOSIS,
    STAY_DAYS,
    SUBTOTAL,
    SUMMARY_TITLE,
    TOTAL,
    LABEL_WORDS,
    expense,
    repair,
)

DATE = (
    r"\d{4}[-/]\d{1,2}[-/]\d{1,2}"
    r"|\d{1,2}[-/. ](?:\d{1,2}|[a-z]{3,9})[-/. ]\d{4}"
    # A two-digit year is only safe between matching separators.
    r"|\d{1,2}[-/][a-z]{3}[-/]\d{2}(?![\d/.-])"
    r"|\d{1,2}-\d{1,2}-\d{2}(?![\d/.-])|\d{1,2}/\d{1,2}/\d{2}(?![\d/.-])"
)
VALUES = {
    "patient_name": r"([a-z][a-z .']{2,59})",
    # Demand "/", "years" or the end after the digits. "31 / F" misread as "3L/F" is an
    # unreadable age, not evidence that the patient is three years old.
    "age": r"(\d{1,3})\s*(?:/|y|$)",
    # "ARN-IP-2¢-487" and "SUN/2026/" are damaged numbers. Half must not pass as the whole.
    "bill_number": r"([\w/-]*\d[\w/-]*)(?<![/-])(?![^\s|,.;:)\]])",
    "policy": r"([a-z]+[\w/-]*\d[\w/-]*)",
    "insured_sum": r"(?:rs\.?|inr|₹)?\s*([\d,]+)",
} | dict.fromkeys(("admission_date", "discharge_date", "dob"), f"({DATE})")
EVERY_LABEL = "|".join(
    [f"(?P<{field}>{spelling})" for field, spelling in LABELS.items()] + [OTHER_LABELS]
)
ANY_LABEL = re.compile(EVERY_LABEL, re.I)
# A colon marks a label. So does a value that can only be a date or a number, which is
# how a sentence such as "admitted on 20 Nov 2026 and discharged on ..." is read.
COLON_LABEL = re.compile(
    rf"(?<![\w/])(?:{EVERY_LABEL})(?:\s*\([dmy/. -]+\))?(?:[\s_—|.-]*[:;]|\s+(?={DATE}|\S*\d))",
    re.I,
)
# "Asha Rao, aged 38 years" or "Mr. Asha Rao | 38 Years"
NAME_AND_AGE = re.compile(
    r"\W*(?:(?:mr|mrs|ms|master|baby)\b\.?\s*)?([a-z][a-z .']{2,59}?)\s*[,|]\s*"
    r"(?:aged\s*)?(\d{1,3}) ?y",
    re.I,
)
PLAIN_LABEL = re.compile(rf"\W*({NO_COLON_NEEDED})(?=[\W_])", re.I)
# 1,20,000 or 120,000. The two amounts in "10,975, 10,975" are not one number.
AMOUNT = r"(?:\d{1,3}(?:, ?\d{2})*, ?\d{3}|\d{1,3}(?:,\d{3})+|\d+)(?:\s?[.,]\s?\d{2}(?!,?\d))?"
# OCR knows no rupee sign and reads it as "%", "®" or "€".
RUPEE = r"(?:rs\.?|inr|[₹%®€])"
MONEY_ROW = re.compile(
    rf"^(.*?[a-z].*?)[\s.:~|_©;+=«»–—-]+{RUPEE}?\s*({AMOUNT})(?:\s?/\s?[-–—~=]?)?(?:(?<=\.\d\d)\s\D{{1,3}}|\s[0Oe@C][0Oer@]?\)?)?[\s|.,]*$",
    re.I,
)
TABLE_HEADING = r"\b(?:service|rendered|particulars|description|amount|debit|balance)\b"
BARE_NUMBER = r"No[.:]*\s+([A-Z]{2,}[-/][\w/-]*\d[\w/-]*)"
# "4 x 5,000" at the start of a row, and a charge followed by the balance of a ledger.
QUANTITY_UNDER = re.compile(rf"\W*(\d{{1,3}})\s?[x×]\s?({AMOUNT})(?=,?\s|$)", re.I)
CHARGE_AND_BALANCE = re.compile(rf"(?<![\w,.])({AMOUNT})[\s|=_-]+({AMOUNT})\W*$")
# The same amount standing alone in its own column.
MONEY_CELL = re.compile(rf"(?:{RUPEE}\s*)?({AMOUNT})(?:\s?/\s?-)?\W*", re.I)
TOTAL_LABEL = rf"\W*(?:{TOTAL})\W*(?:rs\.?|inr|₹)?\W*"
TAX_ROW = r"\W*(?:[csi]?gst|[o0]st|tax)\b"
SERIAL = re.compile(r"^\W*(?!(?:o\.?t|iv|ct|x)\b)\w{1,2}\b[\W_]+(?=\w)", re.I)
UNREADABLE = "Unreadable bill row"
REPAIRED = "Confirm the amount corrected to make the bill add up"
CONTRADICTED = "A bill row where quantity × rate is not its amount"
CONTINUED = r"\bcont(?:d|inued)?\b\W*(?:on|to|from)\W+(?:page|sheet|next)\b"
# "Page | of 2" is a misread "Page 1 of 2".
PAGE_OF = r"\b(?:page|sheet)\s*(\d+|[|li])\s*(?:of|/)\s*(\d+)"
# OCR can split one bill number, as in "SUN/2026/ 91722" or "KIMS-IP-88 136". Its first
# half would match every other bill from that hospital and accuse honest patients.
# "SVP 6619" is one number too.
SPLIT_NUMBER = re.compile(
    r"(?<=[/-])\s+(?=\w)|(?<=\w)\s+(?=[/-]\w)|(?<=\d)\s+(?=\d+$)|(?<=^[A-Z]{3})\s+(?=\d{3,}$)"
)
# "Bed charges 3 12,500.00 37,500.00 0.00" before a final net column.
GROSS_LESS_DISCOUNT = re.compile(
    rf"\s(\d{{1,3}})\s+({AMOUNT})\s\W*({AMOUNT})\s\W*({AMOUNT})\W*$"
)
# The lines of a ruled table can stay between the two, as in "bed | 3] © 11,500".
QUANTITY_RATE = re.compile(
    rf"^(.*?)\s+(\d{{1,3}})(?:[\s|\]\[©=—][\s|\]\[.©=—]*|\s?[x×][\s.]?)({AMOUNT})$", re.I
)
# "Private room 3 17,400.00 - Nil -" in a tax invoice: quantity, amount before tax, no tax.
QUANTITY_GROSS = re.compile(rf"\s(\d{{1,3}})\s+({AMOUNT})\s[^\d]*$")
TIMES_AS_PERCENT = re.compile(rf"(?<![\d.,])(\d{{1,3}})% ?({AMOUNT})(?=\s|$)")
# Some pharmacies print the amount first: "944.00 Inj. Ceftriaxone 1g 8 118.00".
AMOUNT_FIRST = re.compile(
    rf"^\W*({AMOUNT})(?:(?<=\.\d\d)|\s?/\s?-)[\s|]+(?=.*[a-z]{{3}})(\S.*)$", re.I
)
RATE = r"(?:rs\.?|inr|₹)?\s*(?P<rate>[\d,]+(?:\.\d\d)?)(?:/-)?"
ROOM_RATES = [
    rf"(?:@|:|rs\.?|inr|₹)\s*{RATE}\s*(?:/|per)\s*day\s*(?:[x×]|for)\s*(?P<days>\d+)",
    rf"(?P<days>\d+)\s*days?\s*(?:@|at)\s*{RATE}",
]
# "18-Nov-2026 RM101 Ward charges": the date and the item code are not the expense.
DATE_AND_CODE = re.compile(rf"^(?:{DATE})\s+(?:[a-z0]{{1,4}}\d{{2,5}}\s+)?", re.I)


# "(H25.9)", "[H25.9]" or "(ICD-10: H25.9)" after a diagnosis. "(right eye)" stays.
ICD_CODE = re.compile(r"\s*[(\[]\s*(?:icd[^)\]]*|[^)\]\s]*\d[^)\]\s]*)[)\]]?$", re.I)


def normalize(value):
    return re.sub(r"[\W_]+", "", str(value)).casefold()


def parse_date(raw):
    parts = re.split(r"[-/. ]", raw)
    if len(parts[0]) == 4:
        return date(*map(int, parts)).isoformat()
    year = int(parts[2])
    if year < 100:
        # "65" can only be a birth year, because no claim lies in the future.
        year += 2000 if 2000 + year <= date.today().year else 1900
    if parts[1].isdigit():
        return date(year, int(parts[1]), int(parts[0])).isoformat()
    text = f"{parts[0]} {parts[1][:3]} {year}"
    return datetime.strptime(text, "%d %b %Y").date().isoformat()


def number(raw):
    raw = raw.replace(" ", "")
    # "1,200,00" is a decimal point read as a comma.
    if re.search(r",\d\d$", raw) and "." not in raw:
        raw = raw[:-3] + "." + raw[-2:]
    return Decimal(raw.replace(",", ""))


def classify(text):
    for kind, pattern in PAGE_KINDS:
        if re.search(pattern, text, re.I):
            return kind
    return "other"


def labelled_values(text):
    """Yield (field, value) pairs, including both halves of a two-column header."""
    if match := re.match(r"\W*[a-z]{6,}\s*[:;]", text, re.I):
        text = repair(match[0], LABEL_WORDS) + text[match.end() :]
    marks = [
        (m.start(), m.end(), m.lastgroup, m.group()) for m in COLON_LABEL.finditer(text)
    ]
    plain = PLAIN_LABEL.match(text)
    if plain and (not marks or marks[0][0] > plain.start(1)):
        field = next(f for f, s in LABELS.items() if re.fullmatch(s, plain[1], re.I))
        marks.insert(0, (plain.start(1), plain.end(1), field, plain[1]))
    # "रोगी / Patient: Asha Rao आयु / Age: 44" names each label twice. OCR spoils the Hindi
    # name of the next label, and it must not become part of the value before it.
    # "Insured / Patient: Asha Rao" is only an English label with two words.
    before = marks and re.search(r"(\S+)\s*/\s*$", text[: marks[0][0]])
    twice = before and not ANY_LABEL.fullmatch(before[1])
    for index, (_, end, field, _) in enumerate(marks):
        stop = marks[index + 1][0] if index + 1 < len(marks) else len(text)
        value = text[end:stop]
        if twice and index + 1 < len(marks):
            value = re.sub(r"\s\S+\s*/\s*$", "", value)
        if field:
            yield field, value.strip(" |.:;,_-—~©=")


def side_values(row):
    """Columns need no punctuation. A cell that is exactly a label names what follows it,
    up to the next label. A long name can be split over two cells."""
    field, words = None, []
    for _, text, _ in [*row.get("cells", []), (0, "address", 0)]:
        label = re.sub(r"\s*\([a-z. ]+\)$", "", text.strip(" |_:"), flags=re.I)
        match = ANY_LABEL.fullmatch(label)
        if not match and not re.search(r"\w\s*:", text):
            words.append(text.strip(" |_:"))
            continue
        if field and words:
            yield field, " ".join(words)
        field, words = match and match.lastgroup, []


def boxed_values(rows, index, kind):
    """A boxed form prints each label above its value. Match the two by left edge.
    A side panel shares its rows with the table beside it, so look a few rows down."""
    row = rows[index]
    for left, label, _ in row.get("cells", []):
        label = label.strip(" |_")
        match = ANY_LABEL.fullmatch(label)
        if not match and kind == "discharge":
            # "Final Ciagnosis". On a bill, "Diagnostics" is an expense and not this label.
            match = ANY_LABEL.fullmatch(repair(label, LABEL_WORDS))
        if not match or not match.lastgroup:
            continue
        for lower, below in enumerate(rows[index + 1 : index + 4], index + 1):
            if below["y"] - row["y"] > 4 * row["h"]:
                break
            column = [
                value.strip(" |_")
                for start, value, _ in below.get("cells", [])
                if abs(start - left) <= 2 * row["h"]
            ]
            if column:
                column[0] = ICD_CODE.sub("", column[0])
                if ":" not in column[0] and not ANY_LABEL.fullmatch(column[0]):
                    yield match.lastgroup, column[0], lower
                break


def headline(rows):
    """Some summaries print no labels: the illness stands alone right under the title and the
    treatment below it. Return both as (field, value, row), or nothing when unsure."""
    text = " ".join(row["text"] for row in rows)
    titles = [i for i, row in enumerate(rows[:10]) if re.search(SUMMARY_TITLE, row["text"], re.I)]
    if not titles or "diagnosis" in repair(text, ["diagnosis"]).casefold():
        return []  # A label is there, so the illness stands beside it.
    title, found = rows[titles[0]], []
    for index, row in enumerate(rows[titles[0] + 1 : titles[0] + 7], titles[0] + 1):
        left, words, _ = (row.get("cells") or [(0, row["text"], 0)])[0]
        column = (title.get("cells") or [(0,)])[0][0]
        if abs(left - column) > 2 * title["h"] or not re.search(r"[a-z]{4}", words, re.I):
            continue  # a scrap of the side panel
        if len(words) > 60 or re.search(rf":|[.](?:\s|$)|{NOT_AN_ILLNESS}", words, re.I):
            return []
        if ANY_LABEL.match(words):
            return []
        found.append((words, index))
        if len(found) == 2:
            return [(f, *line) for f, line in zip(("diagnosis", "procedure"), found)]
    return []


def read_value(field, raw):
    """Return a clean value, None when it is not usable, or raise on an impossible date."""
    if field == "diagnosis":
        # Drop a trailing ICD code such as (H25.9) or [H25.9]. Keep words such as (right eye).
        words = ICD_CODE.sub("", raw).strip(" (")
        return words if re.search(r"[a-z]{3}", words, re.I) else None
    if field not in VALUES:
        return raw or None
    if field == "patient_name":
        raw = re.sub(r"[^\w\s.']|_", "", raw)
        if re.search(TABLE_HEADING, raw, re.I):
            return None  # The heading of a table beside a side panel.
    if field == "bill_number":
        raw = SPLIT_NUMBER.sub("", raw)
    if "date" in field:
        raw = raw.replace("@", "0")  # how OCR sees a slashed zero
    match = re.match(VALUES[field], raw, re.I)
    if not match:
        return None
    if field.endswith("_date") or field == "dob":
        return parse_date(match[1])
    return match[1].strip(" .")


def parse(rows, page):
    text = " \n ".join(row["text"] for row in rows)
    kind = classify(text)
    doc = dict(kind=kind, page=page, rows=rows, observations={}, lines=[], issues=[])
    in_table = False
    for index, row in enumerate(rows):
        text = row["text"].strip(" |")
        source = {"page": page, "row": index}
        found = list(labelled_values(text))
        if match := NAME_AND_AGE.match(text):
            found += [("patient_name", match[1]), ("age", match[2])]
        found += [*side_values(row), *boxed_values(rows, index, kind)]
        if kind == "bill" and index < 10:
            # "No. PVH-IP/10447" alone in a corner of the heading is the bill's own number.
            cells = [re.fullmatch(BARE_NUMBER, c[1].strip(" |")) for c in row.get("cells", [])]
            found += [("bill_number", match[1]) for match in cells if match]
        if kind != "discharge" and re.match(rf"\W*(?:{SHORT_DIAGNOSIS})\b", text, re.I):
            found = [item for item in found if item[0] != "diagnosis"]
        for field, raw, *line in found:
            try:
                value = read_value(field, raw)
            except ValueError:
                # A clear "31/02/2026" is evidence. "19/Now/2026" and "88/12/2026" are ours.
                clear = row.get("confidence", 100) >= 80
                if clear and re.match(r"(?:[0-2]?\d|3[01])[-/.](?:0?\d|1[0-2])\b", raw):
                    doc["issues"].append("Invalid calendar date")
                continue
            if value:
                place = dict(source, row=line[0]) if line else source
                doc["observations"].setdefault(field, dict(value=value, **place))
        if row.get("panel"):
            continue  # "Rate per day Rs. 9,500" beside the table is no charge.
        if kind == "bill" and "total" not in doc:
            in_table = read_bill_row(doc, text, source, in_table)
        elif kind == "bill" and (money := MONEY_ROW.match(text)):
            # "Net payable" after a discount is what the insurer really owes. An advance
            # is the patient's own money and changes nothing.
            # A lower net that no advance explains is a reduction under another name.
            since = " ".join(r["text"] for r in rows[doc["total"]["row"] + 1 : index])
            lower = 0 < number(money[2]) < doc["total"]["amount"]
            net = re.fullmatch(TOTAL_LABEL, money[1], re.I) and lower
            paid = re.search(r"advance|deposit|paid|receiv|receipt", since, re.I)
            if re.search(REDUCTION, money[1], re.I) and number(money[2]) or (
                net and not paid
            ):
                doc["issues"].append("Check advance or discount on the bill")
            named = re.fullmatch(TOTAL_LABEL, money[1], re.I)
            if named and float(number(money[2])) - doc["total"]["amount"] >= 1:
                doc["issues"].append("A later total on the bill is higher")
    if kind == "discharge" and "diagnosis" not in doc["observations"]:
        for field, value, row in headline(rows):
            if value := read_value(field, value):
                doc["observations"].setdefault(field, dict(value=value, page=page, row=row))
    if kind == "bill":
        part = re.search(PAGE_OF, " ".join(row["text"] for row in rows), re.I)
        numbers = part.groups() if part else (1, 1)
        doc["part"], doc["pages"] = (int(re.sub(r"\D", "1", str(n))) for n in numbers)
        if running_balance(doc):
            return doc
        if "total" in doc:
            rows_read = [(line["label"], line["amount"]) for line in doc["lines"]]
            total = Decimal(str(doc["total"]["amount"]))
            doc["lines"] = doc["lines"][: charged_rows(rows_read, total)]
        prove_table(doc)
        if skipped_row(doc) and ("total" not in doc or mismatch(doc)):
            doc["issues"].append(UNREADABLE)
    return doc


def charged_rows(rows, total):
    """How many (name, amount) rows are charges. A tax invoice prints "Taxable value" and
    "GST" under rows that already include them. When the rows above add up to the total,
    what follows repeats money."""
    running = Decimal(0)
    for count, (_, amount) in enumerate(rows, 1):
        running += Decimal(str(amount))
        if count > 2 and running == total:
            repeats = all(expense(name) == "unknown" for name, _ in rows[count:])
            return count if repeats else len(rows)
    return len(rows)


def running_balance(doc):
    """A ledger prints the balance after every charge: "Nursing 1,200 6,700". When each
    balance is the one before it plus the charge, every row has proved itself. The last
    balance may still differ from the printed total, and then the total is the forged one."""
    balance, given_back, lines, lost = Decimal(0), Decimal(0), [], False
    for index, row in enumerate(doc["rows"]):
        pair = CHARGE_AND_BALANCE.search(row["text"])
        if not pair or "total" in doc and index >= doc["total"]["row"]:
            continue
        charge, after = number(pair[1]), number(pair[2])
        name = row["text"][: pair.start()]
        if balance - charge == after and re.search(DEDUCTION, name, re.I):
            balance = after
            given_back += charge
            continue
        if not charge or balance + charge != after:
            # "Day total 22-Oct-2026 14,995" is no charge. Anything else that does not follow
            # from the balance above it means that we lost a row.
            lost |= bool(lines) and not re.search("total", name, re.I)
            continue
        balance = after
        edge = min((right for _, text, right in row.get("cells", []) if pair[1] in text), default=0)
        line = named_line(doc, index, edge or float("inf"), charge)
        if expense(line["label"]) == "unknown":
            line["label"] = name.strip(" |_.:-")
        if expense(line["label"]) == "room" and not re.search(STAY_DAYS, name, re.I):
            line["rate"] = float(charge)  # one row for each day
        lines.append(line)
    if len(lines) < 3:
        return False
    if lost:
        # The balances must not be added up as charges and then called a forged total.
        doc["issues"].append(UNREADABLE)
        return False
    doc["lines"] = lines
    doc["issues"] = [i for i in doc["issues"] if i not in (UNREADABLE, CONTRADICTED)]
    doc["given_back"] = float(given_back)
    if given_back:
        doc["issues"].append("Check advance or discount on the bill")
    return True


def prove_table(doc):
    """Arithmetic can find the table. When a column of numbers adds up to the total printed
    below it, those rows are the bill, whatever surrounds them. A forged total proves
    nothing, so it still fails the later check."""
    adds_up = (
        "total" in doc and doc["lines"] and not doc["issues"] and not mismatch(doc)
    )
    numbers = [
        (right, index, number(match[1]))
        for index, row in enumerate(doc["rows"])
        for _, text, right in row.get("cells", [])
        if (match := MONEY_CELL.fullmatch(text))
    ]
    for last, (edge, total_row, total) in enumerate(numbers):
        if "total" in doc and doc["total"]["row"] != total_row:
            continue
        # Text from a side panel can share the row, so test each piece on its own.
        label = next(
            (
                text
                for _, text, right in doc["rows"][total_row]["cells"]
                if right < edge
                and re.fullmatch(TOTAL_LABEL, text.strip(" .:~|=-_"), re.I)
            ),
            None,
        )
        height = doc["rows"][total_row]["h"]
        column = [
            entry for entry in numbers[:last] if abs(entry[0] - edge) <= 1.5 * height
        ]
        if not label:
            continue
        for start in range(len(column) - 2):
            if sum(value for *_, value in column[start:]) == total:
                rates = {
                    line["row"]: dict(rate=line["rate"])
                    for line in doc["lines"]
                    if "rate" in line
                }
                lines = [
                    named_line(doc, index, right, value) | rates.get(index, {})
                    for right, index, value in column[start:]
                ]
                # Its names replace ours only when every one is a known expense, because
                # a side panel can otherwise leak into a name.
                known = recognised(dict(lines=lines)) == len(lines)
                if known or (not adds_up and all(line["label"] for line in lines)):
                    place = dict(page=doc["page"], row=total_row)
                    doc["lines"] = lines
                    doc["total"] = dict(label=label, amount=float(total), **place)
                    doc["issues"] = [i for i in doc["issues"] if i != UNREADABLE]
                return


def named_line(doc, index, edge, amount):
    """The expense is the nearest known wording to the left of its amount. A tilted photo
    can leave the amount one row below its name."""

    def names(cells):
        return [
            SERIAL.sub("", text).strip(" |_.:-")
            for _, text, right in reversed(cells)
            if right < edge and re.search(r"[a-z]{2}", text, re.I)
        ]

    row = doc["rows"][index]
    words = names(row.get("cells", []))
    above = doc["rows"][index - 1].get("cells", []) if index else []
    # The number of a side panel further right is not that row's amount.
    if not any(MONEY_CELL.fullmatch(t) and right <= edge + row["h"] for _, t, right in above):
        words += names(above)
    known = [text for text in words if expense(text) != "unknown"]
    label = (known or words or [""])[0]
    return dict(label=label, amount=float(amount), page=doc["page"], row=index)


def skipped_row(doc):
    """OCR can drop a faint row entirely. The hole it leaves in the table gives it away."""
    if "named" in doc and doc["lines"] and "total" in doc:
        # Every name has its "4 x 5,000" below it. A name without one has lost its amount.
        used = {line["row"] for line in doc["lines"]} | set(doc["named"])
        between = range(min(used), doc["total"]["row"])
        if any(
            row not in used and expense(doc["rows"][row]["text"]) != "unknown"
            for row in between
        ):
            return True
    entries = doc["lines"] + ([doc["total"]] if "total" in doc else [])
    if not entries:
        return False
    # Headings and subtotals fill their own space, so measure every printed row.
    first, last = entries[0]["row"], entries[-1]["row"]
    tops = [row["y"] for row in doc["rows"][first : last + 1]]
    gaps = [below - above for above, below in zip(tops, tops[1:])]
    return len(gaps) >= 3 and max(gaps) > 1.9 * statistics.median(gaps) > 0


def restore_times(text):
    """OCR reads "4 x 5,000" as "4% 5,000". It was a times sign when the row prints the product."""

    def times(match):
        product = int(match[1]) * number(match[2])
        others = text[: match.start()] + " | " + text[match.end() :]
        return f"{match[1]} x {match[2]}" if has_figure(others, product) else match[0]

    return TIMES_AS_PERCENT.sub(times, text)


def amount_last(text):
    """Move a leading amount to the end, where every other bill has it. A second amount on
    the row must be its rate, so it has to divide the first one."""
    first = AMOUNT_FIRST.match(text)
    if not first:
        return text
    rest = re.sub(r"\s*\([^)]*\)\s*$", "", first[2])
    other = MONEY_ROW.match(rest)
    if other and (not number(other[2]) or number(first[1]) % number(other[2])):
        return text
    return f"{rest} {first[1]}"


def quantity_under(doc, text, source):
    """Some bills print "4 x 5,000" in small type below the name of the expense. The amount
    stands beside either of the two, or OCR lost it, and then the product gives it."""
    under = QUANTITY_UNDER.match(text)
    quantity, rate = int(under[1]), number(under[2])
    index, amount = source["row"], quantity * rate
    above = doc["lines"][-1] if doc["lines"] else dict(row=None)
    if above["row"] != index - 1:
        # The name is just above, perhaps beside or below a scrap of a side panel.
        near = [
            text.strip(" |_.:-")
            for row in reversed(doc["rows"][max(0, index - 2) : index])
            for _, text, _ in row.get("cells") or [(0, row["text"], 0)]
            if not QUANTITY_UNDER.match(text)
        ]
        label = next((text for text in near if expense(text) != "unknown"), "")
        above = dict(label=label or (near or [""])[0], amount=float(amount), **source)
        doc["lines"].append(above)
    doc.setdefault("named", []).append(index - 1)
    printed = re.fullmatch(rf"\W*({AMOUNT})\W*", text[under.end() :])
    if above["amount"] != amount or printed and number(printed[1]) != amount:
        doc["issues"].append(CONTRADICTED)
    elif expense(above["label"]) == "room":
        above["rate"] = float(rate)
        doc.setdefault("room", dict(icu=False, **source)).update(
            rate=float(rate), days=quantity
        )
    return True


def read_bill_row(doc, text, source, in_table):
    """Add a line, room or total to the bill. Return whether we are inside the table."""
    text = restore_times(text)
    # "30,000/- Room" is a charge even when the heading above it could not be read.
    if in_table or re.match(r"\W*\d[\d,]*\s?/\s?-\s", text):
        moved = amount_last(text)
        in_table = in_table or moved != text and expense(text) != "unknown"
        text = moved
    rate = days = 0
    if re.search(rf"\broom\b|\bbed\b|\bward\b|\bcabin|accommodation|{ICU}", text, re.I):
        room = doc.setdefault("room", dict(icu=False, **source))
        room["icu"] |= bool(re.search(ICU, text, re.I))
        for pattern in ROOM_RATES:
            if match := re.search(pattern, text, re.I):
                rate, days = float(number(match["rate"])), int(match["days"])
                room.update(rate=rate, days=days, **source)
                break
    if re.search(
        r"(?:particulars|description|service|item|charge).*(?:amount|rate|value)"
        r"|^\W*(?:s\.?\s?)?no\.?\s+(?:particulars|description)\b"
        r"|^\W*amount\s+(?:particulars|description|service|item)",
        text,
        re.I,
    ):
        return True
    if re.search(f"{PAGE_OF}|{CONTINUED}", text, re.I):
        return in_table
    if QUANTITY_UNDER.match(text):
        return quantity_under(doc, text, source)
    money = MONEY_ROW.match(text)
    if not money:
        if in_table and re.search(r"\d", text):
            doc["issues"].append(UNREADABLE)
        return in_table
    label, amount = money[1].strip(" |_.:-"), number(money[2])
    if re.search(SUBTOTAL, label, re.I):
        if re.search("brought|b/f", label, re.I):
            doc["brought"] = float(amount)
        elif re.search("carried|c/f", label, re.I):
            doc["total"] = dict(
                label=label, amount=float(amount), carried=True, **source
            )
        return True  # Only a table has subtotals, even when its heading was unreadable.
    # A total row may repeat its amount under Gross, Discount and Net columns.
    # The leader before it can end in a scrap, as in "AMOUNT BILLED ~ : : we Rs. 9,000".
    label = re.sub(r"(?:\s+[^\w\s]+){2,}\s+\w{1,2}$", "", label)
    words = re.sub(r"[\s\d.,]+$", "", label)
    known = expense(label) != "unknown"
    # Whatever its name, a row equal to everything above it is a total, not an expense.
    adds_up = len(doc["lines"]) > 2 and amount == line_sum(doc)
    # A bilingual bill prints "कुल योग / TOTAL", and OCR spoils the Hindi half.
    named_total = any(re.fullmatch(TOTAL_LABEL, w, re.I) for w in [words, *words.split("/")])
    if named_total or (adds_up and not known):
        doc["total"] = dict(label=words, amount=float(amount), **source)
        return False
    if re.search(DEDUCTION, label, re.I):
        doc["issues"].append("Check advance or discount on the bill")
        doc["given_back"] = doc.get("given_back", 0) + float(amount)
        return in_table
    # Before the table only "250.00" or "250/-" can be an expense, never a bare number. When
    # the heading was unreadable, a known expense with quantity × rate = amount is one too.
    columns = QUANTITY_RATE.match(label)
    proven = columns and known and int(columns[2]) * number(columns[3]) == amount
    paise = re.search(r"[.,]\s?\d\d$|/\s?\W?\W*$|\d [0Oe]{2}$", text)
    if not in_table and not paise and not proven:
        return in_table
    if ":" in label:
        return in_table
    if columns := GROSS_LESS_DISCOUNT.search(label):
        quantity, rate, gross, discount = map(number, columns.groups())
        if quantity * rate == gross:
            # The row proves its own amount, even when the last column is smudged.
            label, amount = label[: columns.end(3)], gross - discount
            label = label[: columns.end(2)] if not discount else label
    if not amount:
        # "GST 0.00" is nothing. A zero beside other money is a misread column.
        if re.search(r"\d[.,]\d\d\b", label):
            doc["issues"].append(UNREADABLE)
        return in_table
    # "ICU (2 days @ Rs 11,000) 22,000" proves its own rate, so several stays can be told apart.
    stay = dict(rate=rate) if rate and rate * days == amount else {}
    if columns := QUANTITY_RATE.match(label):
        quantity, rate = int(columns[2]), number(columns[3])
        if quantity * rate == amount:
            label = columns[1]
            if expense(label) == "room":
                room = doc.setdefault("room", dict(icu=False, **source))
                stay = dict(rate=float(rate))
                room.update(stay, days=quantity, **source)
        elif quantity:
            # One digit misread in both the row and the total still adds up. This does not.
            doc["issues"].append(CONTRADICTED)
    elif expense(label) == "room" and (columns := QUANTITY_GROSS.search(label)):
        quantity, gross = int(columns[1]), number(columns[2])
        if quantity and gross == amount and not amount % quantity:
            stay = dict(rate=float(amount / quantity))
    label = DATE_AND_CODE.sub("", label).lstrip(" |_.:-[]")
    # Remove a serial number, even when "7" was read as "is" or "(7 |".
    label = SERIAL.sub("", label)
    label = re.sub(r"[\s\d$.,]{4,}$|\s(?:\d{1,3}|[a-z])$", "", label) or label
    label = re.sub(r"[\s.,_:|-]+$|\s*(?:rs\.?|inr|₹)$", "", label, flags=re.I)
    if amount != int(amount):
        doc["issues"].append("Fractional line requires paise review")
    doc["lines"].append(dict(label=label, amount=float(amount), **stay, **source))
    return True


def line_sum(doc):
    return sum((Decimal(str(line["amount"])) for line in doc["lines"]), Decimal(0))


def mismatch(doc):
    """Less than a rupee is stray ink after the decimal point, not a forged total."""
    if "total" not in doc or not doc["lines"]:
        return False
    expected = line_sum(doc) + Decimal(str(doc.get("brought", 0)))
    return abs(expected - Decimal(str(doc["total"]["amount"]))) >= 1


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


def recognised(doc):
    """Amounts prove themselves by adding up. Expense names do not, so count known ones."""
    return sum(expense(line["label"]) != "unknown" for line in doc["lines"])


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


def has_figure(text, amount):
    return amount in map(number, re.findall(rf"(?<![\d,.]){AMOUNT}", text))


def vote(doc, attempts):
    """Let readings that found the same rows vote on each amount. A misread digit loses,
    and paise that differ between readings are speckle. A forged total still disagrees."""
    ours = amounts(doc)
    peers = [
        seen
        for seen in attempts
        # A row lost above and a scrap gained below keep the length and move every amount.
        if len(seen) == len(ours) and sum(a == b for a, b in zip(ours, seen)) * 2 >= len(ours)
    ]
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
            bill["issues"] = [i for i in bill["issues"] if i != UNREADABLE]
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
    if any(line["amount"] % 1 for line in lines):
        # Whichever reader or proof supplied the line. Repeats collapse below.
        issues.append("Fractional line requires paise review")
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
