"""Turn OCR rows into observations. Each one keeps its page and row, so an officer can
check it. Conflicting evidence is kept, never silently resolved.

Three ideas make this independent of any one hospital's layout:
1. A label can sit anywhere in a row, and the next label ends its value.
2. On a bill row the last number is the amount, whatever columns come before it.
3. The printed total is a checksum. It tells us whether we read the bill correctly.
"""

import re
import statistics
from datetime import date, datetime
from decimal import Decimal

from app.vocabulary import (
    ADVANCE_RECEIPT,
    ATTENDANT,
    DEDUCTION,
    ICU,
    LABEL_WORDS,
    LABELS,
    NO_COLON_NEEDED,
    NOT_AN_ILLNESS,
    OTHER_LABELS,
    NOT_CHARGED,
    PAGE_KINDS,
    REDUCTION,
    SHORT_DIAGNOSIS,
    STAY_DAYS,
    SUBTOTAL,
    SUMMARY_TITLE,
    TOTAL,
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
# "6:20 pm", "6.20 p.m.", "9 PM", "18:20", "1820 hrs" or "18:20:00 hrs", with nothing unread
# behind it but a weekday.
CLOCK = (
    r"(\d\d(?=\d\d\b)|\d{1,2}(?!\d))(?:([:.]?)(\d\d)(?::\d\d)?|(?=\s*[ap]\.?\s?m\b))"
    r"\s*(?:([ap])\.?\s?m\b\.?|(hrs?|hours?)\b\.?)?(?:\W*(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\b)?"
    r"(?!\s*[\w:])"
)
AFTER_DATE = re.compile(rf"(?:{DATE})[T\s,|@(/-]*(?:(?:at|time)\b[\s:.-]*)?{CLOCK}", re.I)
# "Admission time: 18:20" or "Time of discharge 1:40 pm"
OWN_LABEL = re.compile(
    rf"\b(?:time of (admission|discharge)|(admission|discharge) time)[\s:.|-]*{CLOCK}", re.I
)
STAY = ("admission_date", "discharge_date")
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
ITEM_HEADING = r"\W*(?:s\w*\W*no\W*)?(?:particulars|description|services?|items?)\b"
TABLE_HEADING = r"\b(?:service|rendered|particulars|description|amount|debit|balance)\b"
BARE_NUMBER = r"No[.:]*\s+([A-Z]{2,}[-/][\w/-]*\d[\w/-]*)"
# "4 x 5,000" at the start of a row, and a charge followed by the balance of a ledger.
QUANTITY_UNDER = re.compile(rf"\W*(\d{{1,3}})\s?[x×]\s?({AMOUNT})(?=,?\s|$)", re.I)
CHARGE_AND_BALANCE = re.compile(rf"(?<![\w,.])({AMOUNT})[\s|=_-]+({AMOUNT})\W*$")
# The same amount standing alone in its own column.
BILL_TABLE = r"\bamount\b|particulars|grand total|\btotal\W*$"
# "1,536.00" or "2,400/-" at the end of a row, but not "150.00 - 200.00" in a laboratory report.
PRICED_ROW = re.compile(
    r"(?<![-–\d.,])(?<![-–] )\d[\d,]*\d\d(?:[.,]\d\d|\s?/\s?-)[^\w\n]*(?:\w{1,3}[^\w\n]*)?$",
    re.M,
)
MONEY_CELL = re.compile(rf"(?:{RUPEE}\s*)?({AMOUNT})(?:\s?/\s?-)?\W*", re.I)
# A bill with two tables may end in "BILL TOTAL (A + B)".
TOTAL_LABEL = rf"\W*(?:{TOTAL})\W*(?:[a-d](?:\s*[+&]\s*[a-d])+\W*)?(?:rs\.?|inr|₹)?\W*(?:\((?:all days|incl[^)]*)\)\W*)?"
SERIAL = re.compile(r"^\W*(?!(?:o\.?t|iv|ct|x)\b)\w{1,2}\b[\W_]+(?=\w)", re.I)
UNREADABLE = "Unreadable bill row"
CONTRADICTED = "A bill row where quantity × rate is not its amount"
IMPOSSIBLE = "Invalid calendar date"
PAISE = "Fractional line requires paise review"
REDUCED = "Check advance or discount on the bill. The amount shown does not subtract it"
LATER_TOTAL = "A later total on the bill is higher"
# "Day 3 - Friday, 27-Nov-2026" heads the rows of one day. Its year is no amount.
DAY_HEADING = r"\W*day\s?\d{1,2}\W+(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\W+)?\d{1,2}[-/. ]\w{2,9}[-/. ]\d{2,4}\W*"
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
DATE_AND_CODE = re.compile(rf"^(?:{DATE})\s+(?:to\s+(?:{DATE})\s+)?(?:[a-z0]{{1,4}}\d{{2,5}}\s+)?", re.I)


# "(H25.9)", "[H25.9]", "(ICD-10: H25.9)" or "/ H25.9" after a diagnosis. "(right eye)" and the
# vertebrae "D11 / D12" stay.
ICD_CODE = re.compile(
    r"\s*[(\[]\s*(?:icd[^)\]]*|[^)\]\s]*\d[^)\]\s]*)[)\]]?$"
    r"|(?<=[a-z]{3}) */ *[a-z][\doqil]\d(?:\.\d{1,2})?$",
    re.I,
)


def normalize(value):
    return re.sub(r"[\W_]+", "", str(value)).casefold()


def parse_date(raw):
    parts = re.split(r"[-/. ]", raw)
    if len(parts[0]) == 4:
        return date(*map(int, parts)).isoformat()
    year = int(parts[2])
    if year < 100:
        # "65" can only be a birth year. A claim may be dated a little ahead, but not decades.
        year += 2000 if 2000 + year <= date.today().year + 1 else 1900
    if parts[1].isdigit():
        return date(year, int(parts[1]), int(parts[0])).isoformat()
    text = f"{parts[0]} {parts[1][:3]} {year}"
    return datetime.strptime(text, "%d %b %Y").date().isoformat()


def read_clock(match):
    """Minutes since midnight, and what shows which half of the day is meant: "am/pm", "24" for
    a 24-hour clock, or "" when "6:20" could be either. None when it is no usable time."""
    hour, mark, minute, half, hours = match.groups()[-5:]
    hour, minute = int(hour), int(minute or 0)
    if hour > 23 or minute > 59 or not (half or hours or mark == ":"):
        return None
    if half:
        if (hour > 12 and half in "aA") or (hour == 0 and half in "pP"):
            return None
        hour = hour % 12 + 12 * (half in "pP")
    if not hour and not minute:
        return None  # Software prints 00:00 when nobody entered a time.
    return hour * 60 + minute, "am/pm" if half else "24" if hours or hour > 12 or not hour else ""


def read_times(row, found):
    """The printed admission and discharge times of a clearly read row, as (field, date, minutes,
    clock). The date is None when the time has a label of its own."""
    seen = [(field, raw, AFTER_DATE.match(raw)) for field, raw, *_ in found if field in STAY]
    seen += [(f"{(m[1] or m[2]).lower()}_date", None, m) for m in OWN_LABEL.finditer(row["text"])]
    for field, raw, match in seen:
        if not match or not (clock := read_clock(match)):
            continue
        digits = "".join(part or "" for part in match.groups()[-5:-2])
        words = [sure for word, sure in row.get("sure", []) if digits in word]
        if min([row.get("confidence", 100), *words]) < 80:
            continue
        try:
            yield field, raw and read_value(field, raw), *clock
        except ValueError:
            continue


def number(raw):
    raw = raw.replace(" ", "")
    # "1,200,00" is a decimal point read as a comma.
    if re.search(r",\d\d$", raw) and "." not in raw:
        raw = raw[:-3] + "." + raw[-2:]
    return Decimal(raw.replace(",", ""))


def named_kind(text):
    return next((k for k, pattern in PAGE_KINDS if re.search(pattern, text, re.I)), "other")


def classify(text):
    kind = named_kind(text)
    # A pharmacy memo names tablets like a prescription, and page 1 of a long bill can lose its
    # heading. Row after row that ends in money is a bill, and its charges must not vanish.
    if kind in ("id", "prescription", "other") and not re.search(NOT_CHARGED, text, re.I):
        enough = 3 if re.search(BILL_TABLE, text, re.I) else 5
        return "bill" if len(PRICED_ROW.findall(text)) >= enough else kind
    # Some hospitals print the bill number on the summary too. Nothing else there is a bill.
    title = re.search(rf"{SUMMARY_TITLE}|course in hospital", text, re.I)
    if kind == "bill" and title and not PRICED_ROW.search(text):
        return named_kind(re.sub(r"\bbil+\s?(?:no|number|ref)", "", text, flags=re.I))
    if kind == "bill" and re.search(ADVANCE_RECEIPT, text, re.I | re.S):
        return kind if PRICED_ROW.search(text) or re.search(BILL_TABLE, text, re.I) else "other"
    return kind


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
            yield field, value.strip(" |.:;,_-—~©=‘’`*")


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


# The heading beside "Patient" or "Diagnosis" when the values stand in the row below.
HEADING = r"(?:age\W*(?:sex|gender)?|sex|gender|(?:procedure|surgery|operation)(?: or treatment)?)"


def read_value(field, raw):
    """Return a clean value, None when it is not usable, or raise on an impossible date."""
    if field == "diagnosis":
        # Drop a trailing ICD code such as (H25.9) or [H25.9]. Keep words such as (right eye).
        words = ICD_CODE.sub("", raw).strip(" (")
        heading = re.fullmatch(rf"{HEADING}\W*", words, re.I)
        return words if re.search(r"[a-z]{3}", words, re.I) and not heading else None
    if field not in VALUES:
        return raw or None
    if field == "patient_name":
        raw = re.sub(r"[^\w\s.']|_", "", raw)
        raw = re.sub(rf"(?<=\w) +{HEADING}$", "", raw, flags=re.I)
        if re.search(TABLE_HEADING, raw, re.I) or re.fullmatch(HEADING, raw.strip(), re.I):
            return None  # The next heading of a table, whose values stand in the row below.
        if expense(raw) != "unknown":
            return None  # A bill row beside a side panel.
    if field == "bill_number":
        raw = SPLIT_NUMBER.sub("", raw)
    if "date" in field:
        raw = raw.replace("@", "0")  # how OCR sees a slashed zero
    match = re.match(VALUES[field], raw, re.I)
    if not match:
        return None
    if field == "dob" and (born := parse_date(match[1])) > date.today().isoformat():
        return "19" + born[2:]  # nobody is born next year, so "27" means 1927
    if field.endswith("_date") or field == "dob":
        return parse_date(match[1])
    return match[1].strip(" .")


def side_by_side(rows):
    """Some bills print two tables beside each other. Put the right one below the left one."""
    for index, row in enumerate(rows):
        heads = [cell[0] for cell in row.get("cells", []) if re.match(ITEM_HEADING, cell[1], re.I)]
        if len(heads) != 2:
            continue
        halves = [], []
        for part in rows[index:]:
            for right, half in enumerate(halves):
                cells = [c for c in part["cells"] if (c[0] > heads[1] - row["h"]) == bool(right)]
                if cells:
                    half.append(dict(part, cells=cells, text=" ".join(c[1] for c in cells)))
        return rows[:index] + halves[0] + halves[1]
    return rows


def parse(rows, page):
    text = " \n ".join(row["text"] for row in rows)
    kind = classify(text)
    if kind == "bill":
        rows = side_by_side(rows)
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
        if times := list(read_times(row, found)):
            doc.setdefault("times", []).extend(times)
        for field, raw, *line in found:
            try:
                value = read_value(field, raw)
            except ValueError:
                # A clear "31/02/2026" is evidence. "19/Now/2026" and "88/12/2026" are ours.
                clear = row.get("confidence", 100) >= 80
                if clear and re.match(r"(?:[0-2]?\d|3[01])[-/.](?:0?\d|1[0-2])\b", raw):
                    doc["issues"].append(IMPOSSIBLE)
                continue
            if value:
                place = dict(source, row=line[0]) if line else source
                doc["observations"].setdefault(field, dict(value=value, **place))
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
            # "Concession 8.00" is a misread 0.00, unless the net below it is lower too.
            given = re.search(REDUCTION, money[1], re.I) and number(money[2]) >= 10
            if given or net and not paid:
                doc["issues"].append(REDUCED)
            named = re.fullmatch(TOTAL_LABEL, money[1], re.I)
            if named and float(number(money[2])) - doc["total"]["amount"] >= 1:
                doc["issues"].append(LATER_TOTAL)
    if kind == "discharge" and "diagnosis" not in doc["observations"]:
        for field, value, row in headline(rows):
            if value := read_value(field, value):
                doc["observations"].setdefault(field, dict(value=value, page=page, row=row))
    if kind == "bill":
        part = re.search(PAGE_OF, " ".join(row["text"] for row in rows), re.I)
        numbers = part.groups() if part else (1, 1)
        doc["part"], doc["pages"] = (int(re.sub(r"\D", "1", str(n))) for n in numbers)
        only = doc.get("group_total")
        if only and "total" not in doc and Decimal(str(only["amount"])) == line_sum(doc):
            doc["total"] = only  # the only group is the whole bill
        if running_balance(doc):
            return doc
        if "total" in doc:
            rows_read = [(line["label"], line["amount"]) for line in doc["lines"]]
            total = Decimal(str(doc["total"]["amount"]))
            doc["lines"] = doc["lines"][: charged_rows(rows_read, total)]
        clear_stray_paise(doc)
        prove_table(doc)
        drop_group_heads(doc)
        accept_exact_sum(doc)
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


def drop_group_heads(doc):
    """Some bills print "Investigations 11,350" and then the tests that make it up. When every
    row belongs to such a group, the heads count all the money a second time."""
    lines, total = doc["lines"], doc.get("total")
    if not total or line_sum(doc) != 2 * Decimal(str(total["amount"])):
        return
    items, owed = [], Decimal(0)
    for line in lines:
        amount = Decimal(str(line["amount"]))
        if not owed:
            owed = amount  # the head of the next group
            continue
        items.append(line)
        owed -= amount
        if owed < 0:
            return
    if not owed:
        doc["lines"] = items


def clear_stray_paise(doc):
    """A dotted zero reads as an eight, so "2,400.00" became 2,400.08. When .08 is the only
    fraction on the whole bill, it is ink. A real bill with paise shows other fractions too."""
    money = [*doc["lines"], *([doc["total"]] if "total" in doc else [])]
    if {round(item["amount"] % 1, 2) for item in money} == {0, 0.08}:
        for item in money:
            item["amount"] = float(int(item["amount"]))
        doc["issues"] = [issue for issue in doc["issues"] if issue != PAISE]


def accept_exact_sum(doc):
    """When the rows add up to the total to the paisa, the paise are real. A concession that
    leaves the total at the full sum was a misread zero."""
    if adds_up_exactly(doc):
        settled = {PAISE, REDUCED} if 0 < doc.get("given_back", 0) < 10 else {PAISE}
        doc["issues"] = [issue for issue in doc["issues"] if issue not in settled]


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
        doc["issues"].append(REDUCED)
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
        and not re.search(SUBTOTAL, row["text"], re.I)
        and number(match[1])
    ]
    # Beside "Gross" and "Discount" the last column is what the patient really paid.
    by_total = sorted(enumerate(numbers), key=lambda entry: (entry[1][1], -entry[1][0]))
    for last, (edge, total_row, total) in by_total:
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


def read_room(doc, text, source):
    """Note the room a row speaks of. Return its daily rate and days, or zeros."""
    beds = rf"\broom\b|\bbed\b|\bward\b|\bcabin|accommodation|{ICU}"
    if not re.search(beds, text, re.I) or re.search(ATTENDANT, text, re.I):
        return 0, 0
    room = doc.setdefault("room", dict(icu=False, **source))
    room["icu"] |= bool(re.search(ICU, text, re.I))
    for pattern in ROOM_RATES:
        if match := re.search(pattern, text, re.I):
            rate, days = float(number(match["rate"])), int(match["days"])
            room.update(rate=rate, days=days, **source)
            return rate, days
    return 0, 0


def read_stay(doc, label, amount, rate, days, source):
    """Check quantity × rate = amount. Return the label and the daily rate, if this is a room."""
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
    return label, stay


def clean_label(label):
    """The name of an expense without its date, code, serial number and stray figures."""
    label = DATE_AND_CODE.sub("", label).lstrip(" |_.:-[]")
    # Remove a serial number, even when "7" was read as "is" or "(7 |".
    label = DATE_AND_CODE.sub("", SERIAL.sub("", label))
    label = re.sub(r"[\s\d$.,]{4,}$|\s(?:\d{1,3}|[a-z])$", "", label) or label
    return re.sub(r"[\s.,_:|-]+$|\s*(?:rs\.?|inr|₹)$", "", label, flags=re.I)


def read_bill_row(doc, text, source, in_table):
    """Add a line, room or total to the bill. Return whether we are inside the table."""
    text = restore_times(text)
    # "30,000/- Room" is a charge even when the heading above it could not be read.
    if in_table or re.match(r"\W*\d[\d,]*\s?/\s?-\s", text):
        moved = amount_last(text)
        in_table = in_table or moved != text and expense(text) != "unknown"
        text = moved
    rate, days = read_room(doc, text, source)
    if re.search(
        r"(?:particulars|description|service|item|charge).*(?:amount|rate|value)"
        r"|^\W*(?:s\.?\s?)?no\.?\s+(?:particulars|description)\b"
        r"|^\W*amount\s+(?:particulars|description|service|item)",
        text,
        re.I,
    ):
        return True
    if re.search(f"{PAGE_OF}|{CONTINUED}", text, re.I) or re.fullmatch(DAY_HEADING, text, re.I):
        return in_table
    if QUANTITY_UNDER.match(text):
        return quantity_under(doc, text, source)
    # A slashed or dotted zero in the paise reads as a letter or a sign, as in "18150.0e".
    text = re.sub(r"(?<=\d[.,])[0oe@©°]{2}(?!\w)", "00", text, flags=re.I)
    # "2.400/-" is a comma read as a point, because paise have two digits.
    text = re.sub(r"(?<![\d.,])(\d{1,3})\.(\d{3})(?=\s?/\s?-)", r"\1,\2", text)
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
        doc["grouped"] = len(doc["lines"])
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
    if not named_total and closes_group(doc, words, amount, source):
        return True
    if named_total or (adds_up and not known):
        doc["total"] = dict(label=words, amount=float(amount), **source)
        return False
    if re.search(DEDUCTION, label, re.I):
        doc["issues"].append(REDUCED)
        doc["given_back"] = doc.get("given_back", 0) + float(amount)
        return in_table
    # Before the table only "250.00" or "250/-" can be an expense, never a bare number. When
    # the heading was unreadable, a known expense with quantity × rate = amount is one too.
    columns = QUANTITY_RATE.match(label)
    proven = columns and known and int(columns[2]) * number(columns[3]) == amount
    paise = re.search(r"[.,]\s?\d\d$|/\s?\W?\W*$|\d [0Oe]{2}$", text)
    if not in_table and not paise and not proven:
        return in_table
    # "Ward: Private" is a detail of the stay. "LAB: CBC, electrolytes" in the table is a charge.
    if ":" in label and not (in_table and known):
        return in_table
    if columns and "." in columns[3] and int(columns[2]) * number(columns[3]) * 100 == amount:
        amount /= 100  # "5 24.00 12000" lost the point that its own product puts back.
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
    label, stay = read_stay(doc, label, amount, rate, days, source)
    if amount != int(amount):
        doc["issues"].append(PAISE)
    doc["lines"].append(dict(label=clean_label(label), amount=float(amount), **stay, **source))
    return True


def closes_group(doc, words, amount, source):
    """ "Department total" may read "Cepar inven total". It equals the rows of its own group."""
    group = doc["lines"][doc.get("grouped", 0) :]
    whole = sum(Decimal(str(line["amount"])) for line in group)
    if not group or whole != amount or not re.search(r"\w\W+total\W*$", words, re.I):
        return False
    doc["group_total"] = dict(label=words, amount=float(amount), **source)
    doc["grouped"] = len(doc["lines"])
    return True


def line_sum(doc):
    return sum((Decimal(str(line["amount"])) for line in doc["lines"]), Decimal(0))


def adds_up_exactly(bill):
    return bool(bill.get("total")) and line_sum(bill) == Decimal(str(bill["total"]["amount"]))


def mismatch(doc):
    """Less than a rupee is stray ink after the decimal point, not a forged total."""
    if "total" not in doc or not doc["lines"]:
        return False
    expected = line_sum(doc) + Decimal(str(doc.get("brought", 0)))
    return abs(expected - Decimal(str(doc["total"]["amount"]))) >= 1


def figures(text):
    return [number(found) for found in re.findall(rf"(?<![\d,.]){AMOUNT}", text)]


def has_figure(text, amount):
    return amount in figures(text)


def recognised(doc):
    """Amounts prove themselves by adding up. Expense names do not, so count known ones."""
    return sum(expense(line["label"]) != "unknown" for line in doc["lines"])
