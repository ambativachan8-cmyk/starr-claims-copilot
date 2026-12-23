"""Read the numbers and lists that the rules need out of the policy wording.

Nothing about a plan is typed into the code. A clause is followed only when it is one of the
sentences below with its blanks filled in. "Up to INR 500", "planned admissions only" or a
new clause could each mean something our rules do not do, so an officer is told which clause
it is. Finding the old number somewhere in the new sentence proves nothing.
"""

import re
from fractions import Fraction
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

import pymupdf

from app.vocabulary import EXCLUDED_ITEMS, LISTED

# Numbers in words, from zero to ninety-nine, and thousands of rupees.
ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen".split()
ONES += "fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
WORDS = {word: n for n, word in enumerate(ONES)}
WORDS |= {word: n * 10 for n, word in enumerate(TENS, 2)}
IN_WORDS = rf"\b(?:(?:{'|'.join(TENS)})(?:[ -](?:{'|'.join(ONES[1:10])}))?|{'|'.join(ONES)})\b"


def digits(match):
    """ "seventy-five" becomes 75 and "four thousand" becomes 4000."""
    *small, last = re.split("[ -]", match[0])
    if last != "thousand":
        return str(sum(WORDS[word] for word in (*small, last)))
    return str(1000 * sum(WORDS[word] for word in small))


def older(match):
    return f"aged {int(match[1]) + 1} or above"  # ages are completed years


def younger(match):
    return f"below {int(match[1]) + 1}"


# Different words for one meaning become the same words, in this order.
SAME = [
    (rf"{IN_WORDS}(?: thousand\b)?", digits),
    (r" ?(?:%|\bper ?cent\b)", "%"),
    (r"(?<!\S)(\S+) \(\1\)", r"\1"),  # seventy (70)
    (r"(?:₹|\brs\b\.?|\brupees\b) ?(?=\d)", "inr "),
    (r"(?<!inr )(?<![\d,.])(\d[\d,]*) rupees\b", r"inr \1"),
    (r"\b(?:a|each|every) day\b", "per day"),
    (r"\bfor (?:each|every) eye\b", "per eye"),
    (r"\b(?:(?:an|the) )?(?:icu|intensive care(?: unit)?)\b", "icu"),
    (r"\b(?:limited to|capped at|up to a maximum of)\b", "up to"),
    (r"\bstart(?: date)? of the first policy\b", "first policy start date"),
    (r"\b(\d+) years?(?= of continuous)", lambda match: f"{int(match[1]) * 12} months"),
    # Every age becomes "aged 61 or above", "below 70" or both.
    (r"(?<=\d) years?(?: of age| old)?\b", ""),
    (r"\b(?:the )?(?:ages?|age of|of age) (?=\d)", "aged "),
    (r"\b(?:from )?(?:aged )?(\d+) to (?=\d)", r"aged \1 or above and up to aged "),
    (r"\bup to aged (\d+)\b", younger),
    (r"\b(\d+) or (?:below|under|younger|less)\b(?! \d)", younger),
    (r"\b(\d+) (?:or|and) (?:over|older|more|above)\b", r"\1 or above"),
    (r"\b(?:from|completed|attained) (?:aged )?(\d+)\b(?: or above| onwards)?", r"aged \1 or above"),
    (r"\b(?:above|over|older than) (?:aged )?(\d+)\b", older),
    (r"\b(?:under|younger than|less than|below) (?:aged )?(\d+)\b", r"below \1"),
    (r"\baged (?=aged )", ""),
]


def plain(text):
    text = " ".join(text.split()).casefold().rstrip(". ")
    for words, meaning in SAME:
        text = re.sub(words, meaning, text)
    return text


LIMIT = r"(?:inr \d[\d,]*|\d+(?:\.\d+)?% of the sum insured)"
PAID = r"(?:(?:paid|payable|covered) )?up to"

# One co-pay tier is a percentage and who pays it. "20% co-pay for persons aged 70 or above"
# may also start with the persons.
COPAY = r"co-?pay(?:ment)?"
CHARGE = rf"(?:an? )?(?:{COPAY} of )?(?P<percent>\d+(?:\.\d+)?)%(?: {COPAY})?"
APPLIES = r"(?: (?:applies|apply|is (?:payable|applicable|charged)|(?:shall|will) apply))?"
EVERYONE = r"(?:to|for|on) (?:every|each|all) (?:admissible )?claims?(?: irrespective of age)?"
# "When all insured persons are 70" is about the others on the policy too, so it is left out.
PERSON = (
    r"(?:(?:when|if|where|for) (?:the insured(?: person| member)? (?:is|has) )?"
    r"|(?:(?:for|to|by) )?(?:(?:the|an?|every|all) )?"
    r"(?:insured(?: persons?| members?)?|persons?|members?|patients?)(?: who)?(?: is| are| has| have)? )?"
)
AGED = (
    r"(?:aged )?(?:(?P<from_age>\d+) or above(?:,? (?:and|but) below (?P<below_age>\d+))?"
    r"|below (?P<under_age>\d+))(?: (?:at|on)(?: the (?:date|day|time) of)? admission)?"
)
WHO = rf"(?:{EVERYONE}|{PERSON}{AGED})"
TIER = [
    rf"{CHARGE}{APPLIES}(?: only)? {WHO}",
    rf"(?:only )?{WHO},? (?:(?:pay|bear)s? )?{CHARGE}{APPLIES}",
]
NEXT_TIER = rf"(?:[.,;]|,? and) (?=(?:an? )?(?:{COPAY} of )?[\d.]+%)"
AFTER_ALL = r",? after all other deductions(?: and sub-limits)?$"
OLDEST = 200  # no upper age

# Clause number: the sentences our rules implement, in small letters and without the last dot.
FORMS = {
    "1.1": [
        r"hospitalisation means admission for at least 24 consecutive hours, except day care "
        r"procedures listed in annexure ii"
    ],
    "1.2": [r"network hospital means a hospital empanelled with starr health"],
    "1.3": [r"sum insured is the maximum amount payable in a policy year"],
    "2.1": [
        r"in-patient treatment: room rent, nursing, doctor and surgeon fees, ot charges, "
        r"medicines, implants, consumables and diagnostics incurred during hospitalisation, "
        r"subject to the limits in section 4"
    ],
    "3.1": [
        r"(?:initial waiting period\. )?(?:expenses for )?any illness contracted "
        r"(?:within|during) (?:the first )?(?P<illness_days>\d+) days (?:of|from) the first "
        r"policy start date (?:is|are) not (?:payable|covered)"
        r"(?:\. this does not apply to|,? except for) accidents"
    ],
    "3.2": [
        r"(?:specific waiting period\. )?(?:treatment (?:of|for) )?(?P<listed>[a-z, -]+) "
        r"(?:is|are) (?:(?:payable|covered) only after|not (?:payable|covered) until) "
        r"(?P<listed_months>\d+) months of continuous cover(?:age)? from the first policy "
        r"start date"
    ],
    "4.1": [
        rf"(?:room rent limit\. )?room rent is {PAID} (?P<room>{LIMIT}) per day for a "
        rf"normal room and (?:up to )?(?P<icu>{LIMIT}) per day for icu",
        rf"(?:room rent limit\. )?room rent is {PAID} (?P<icu>{LIMIT}) per day for icu "
        rf"and (?:up to )?(?P<room>{LIMIT}) per day for a normal room",
    ],
    "4.2": [
        r"(?:proportionate deduction\. )?if the insured stays in a room with rent above the "
        r"limit in 4\.1, room rent is paid up to the limit, and nursing charges, doctor visit "
        r"charges, surgeon fees, anaesthetist fees and ot charges are paid in the same "
        r"proportion as the room rent limit bears to the room rent actually charged\. "
        r"pharmacy, implants, consumables and diagnostics are not reduced"
    ],
    "4.3": [
        rf"(?:cataract sub-limit\. )?cataract surgery is {PAID} (?P<cataract>{LIMIT}) "
        r"per eye, (?:inclusive of|including) all charges, after other deductions"
    ],
    "5.1": [
        r"(?:non-payable items\. )?the following are not payable: (?P<items>[a-z, -]+)"
    ],
    "5.2": [
        r"cosmetic treatment, self-inflicted injury and treatment outside india are excluded"
    ],
}
# "Gloves unless used in theatre" is a condition, not an item.
CONDITION = (
    r"\b(?:unless|except\w*|if|when|where|only|but|not|no|until|exceed\w*|other|in|for|from|"
    r"by|due|with|within|without|before|during|after|below|under|above|over|or|than|least|"
    r"per|every|related|such|similar)\b"
)
# Section 7 is about paperwork, unless it speaks of the amount.
MONEY = rf"%|\binr\b|{COPAY}|deductib|payable|\bpaid\b|reduc|limit|waive|cover|exclu|refus|reject"


def names(text, known):
    """ "cataract, knee replacement and kidney stones" as a list, and whether it is clear."""
    found = [name for name in re.split(r",\s*(?:and\s+)?|\s+and\s+", text) if name]
    return found, not re.search(CONDITION, " ".join(n for n in found if n not in known))


def copay_tiers(text):
    """Every co-pay the clause names, by age, or None when the clause says anything else.
    Two tiers for one age are None too, because the clause does not say which one counts."""
    if re.fullmatch(rf"no {COPAY}{APPLIES}", text):
        return []
    text = re.sub(AFTER_ALL, "", text)
    parts = [text] if re.fullmatch(TIER[1], text) else re.split(NEXT_TIER, text)
    found = [next(filter(None, (re.fullmatch(f, p) for f in TIER)), None) for p in parts]
    if None in found or not re.search(COPAY, text):
        return None
    tiers = []
    for tier in found:
        percent = float(tier["percent"])
        tiers.append(
            dict(
                percent=int(percent) if percent.is_integer() else percent,
                from_age=int(tier["from_age"] or 0),
                below_age=int(tier["below_age"] or tier["under_age"] or OLDEST),
            )
        )
    tiers.sort(key=lambda tier: tier["from_age"])
    ages = [age for tier in tiers for age in (tier["from_age"], tier["below_age"])]
    apart = ages == sorted(ages) and all(t["from_age"] < t["below_age"] for t in tiers)
    return tiers if apart and all(t["percent"] <= 100 for t in tiers) else None


def copay_at(age, terms):
    """The co-pay percentage at this age. One that everybody pays needs no known age."""
    for tier in terms.get("copay", ()):
        everyone = tier["from_age"] == 0 and tier["below_age"] == OLDEST
        if everyone or age is not None and tier["from_age"] <= age < tier["below_age"]:
            return tier["percent"]
    return 0


def terms(clauses):
    """Return the terms these clauses print, and the clauses our rules cannot follow."""
    found, unfamiliar = {}, []
    texts = {code: plain(clause["text"]) for code, clause in clauses.items()}
    for code, forms in FORMS.items():
        text = texts.get(code, "")
        match = next(filter(None, (re.fullmatch(form, text) for form in forms)), None)
        values, clear = match.groupdict() if match else {}, True
        for key in ("illness_days", "listed_months"):
            if key in values:
                values[key] = int(values[key])
        if "items" in values:
            values["items"], clear = names(values["items"], EXCLUDED_ITEMS)
        if "listed" in values:
            values["listed"], clear = names(values["listed"], LISTED)
            # A lost name beside a new one may be the old one reworded, as "cataract
            # surgery" for cataract. Our word list would not know the new name.
            old, now = set(LISTED), set(values["listed"])
            clear = clear and (old <= now or now <= old)
        if match and clear:
            found |= values
        else:
            unfamiliar.append(code)
    tiers = copay_tiers(texts.get("6.1", ""))
    if tiers is None:
        unfamiliar.append("6.1")
    else:
        found |= dict(copay=tiers, copay_last=bool(re.search(AFTER_ALL, texts["6.1"])))
    # Any other new clause may change what is payable.
    unfamiliar += [
        code
        for code, text in texts.items()
        if code not in (*FORMS, "6.1") and not (code[:2] == "7." and not re.search(MONEY, text))
    ]
    return found, unfamiliar


def allowance(limit, insured):
    """Rupees a day from "inr 6,000" or "1% of the sum insured"."""
    value = Fraction(re.search(r"[\d.,]*\d", limit)[0].replace(",", ""))
    return value * insured / 100 if "%" in limit else value


def limits_in_use(policy):
    """Every number these rules took from the policy, with its clause. The model reads the
    same clauses on its own, so an officer can see where the two readers differ."""
    found = policy["terms"]
    # Tiers and age bands have no single number to compare, so the two rows are left out.
    everyone = dict(percent=0, from_age=None, below_age=OLDEST)
    first, *more = found.get("copay") or [everyone]
    if more or first["below_age"] != OLDEST:
        first = dict(percent=None, from_age=None)
    printed = {
        "Normal room, per day": ("4.1", found.get("room")),
        "ICU, per day": ("4.1", found.get("icu")),
        "Cataract, per eye": ("4.3", found.get("cataract")),
        "Co-pay": ("6.1", first["percent"]),
        "Co-pay from age": ("6.1", first["from_age"] or None),
        "Wait for illness": ("3.1", found.get("illness_days")),
        "Wait for listed treatments": ("3.2", found.get("listed_months")),
    }
    limits = {}
    for subject, (code, value) in printed.items():
        if code in policy["unfamiliar"]:
            value = None  # The model still reads it, to help the officer.
        elif value is None:
            continue
        elif isinstance(value, str):
            value = float(allowance(value, 100))
            value = int(value) if value.is_integer() else value  # 40000, or 1 for 1%
        limits[subject] = (code, value)
    return limits


def wording(directory, plan):
    """The clauses of one plan. A replaced PDF is read again without a restart."""
    if not plan.isalnum():
        raise ValueError("Unknown plan")
    file = Path(directory) / f"{plan.lower()}_policy_wording.pdf"
    return read_file(file, plan, file.stat().st_mtime_ns)


# "3. Waiting periods" before 3.1. Longer text there is not a heading, so it stays in the
# clause above it, which then matches no known sentence.
HEADING = r"(?:^| )\d+\. [A-Z][A-Za-z-]*(?: [A-Za-z-]+){0,3}(?= \d+\.\d+ )"


@lru_cache
def read_file(file, plan, changed):
    data = file.read_bytes()
    clauses, title, last = {}, None, None
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        for number, page in enumerate(pdf, 1):
            text = " ".join(page.get_text().split())
            text = re.sub(HEADING, "", re.sub(r" ?\bPage \d+(?: of \d+)?\b", "", text))
            start, *pairs = re.split(r"(?:^| )(\d+\.\d+) ", text)
            if title is None:
                title = start
            elif last and not title.startswith(start):
                # The last sentence runs on from the page before.
                clauses[last]["text"] += " " + start.removeprefix(title).strip()
            for last, words in zip(pairs[::2], pairs[1::2]):
                if last in clauses:
                    # A number printed twice. Both texts together match no known sentence.
                    clauses[last]["text"] += " " + words
                else:
                    clauses[last] = dict(page=number, text=words)
    found, unfamiliar = terms(clauses)
    return dict(
        plan=plan,
        file=file.name,
        sha256=sha256(data).hexdigest(),
        clauses=clauses,
        terms=found,
        unfamiliar=unfamiliar,
    )
