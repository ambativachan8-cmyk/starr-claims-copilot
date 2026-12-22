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

LIMIT = r"(?:inr [\d,]+|[\d.]+% of the sum insured)"
AFTER_ALL = r"(?:,? after all other deductions(?: and sub-limits)?)?"
AGED = (
    r"(?:when|if|where) the insured(?: person)? is "
    r"(?:aged (?P<from_age>\d+)(?: years)? or (?:above|over|older|more)"
    r"|(?:older than|above|over) (?P<over_age>\d+)(?: years)?(?: of age)?)(?: at admission)?"
)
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
        r"(?:initial waiting period\. )?expenses for any illness contracted within "
        r"(?P<illness_days>\d+) days of the first policy start date are not payable\. "
        r"this does not apply to accidents"
    ],
    "3.2": [
        r"(?:specific waiting period\. )?treatment of (?P<listed>[a-z, -]+) is payable only "
        r"after (?P<listed_months>\d+) months of continuous coverage from the first policy "
        r"start date"
    ],
    "4.1": [
        rf"(?:room rent limit\. )?room rent is payable up to (?P<room>{LIMIT}) per day for a "
        rf"normal room and (?P<icu>{LIMIT}) per day for icu"
    ],
    "4.2": [
        r"(?:proportionate deduction\. )?if the insured stays in a room with rent above the "
        r"limit in 4\.1, room rent is paid up to the limit, and nursing charges, doctor visit "
        r"charges, surgeon fees, anaesthetist fees and ot charges are paid in the same "
        r"proportion as the room rent limit bears to the room rent actually charged\. "
        r"pharmacy, implants, consumables and diagnostics are not reduced"
    ],
    "4.3": [
        rf"(?:cataract sub-limit\. )?cataract surgery is paid up to (?P<cataract>{LIMIT}) "
        r"per eye, inclusive of all charges, after other deductions"
    ],
    "5.1": [
        r"(?:non-payable items\. )?the following are not payable: (?P<items>[a-z, -]+)"
    ],
    "5.2": [
        r"cosmetic treatment, self-inflicted injury and treatment outside india are excluded"
    ],
    "6.1": [
        r"no co-?payment applies",
        rf"a co-?payment of (?P<copay>\d+)% applies to every (?:admissible )?claim{AFTER_ALL}",
        rf"a co-?payment of (?P<copay>\d+)% applies {AGED}{AFTER_ALL}",
    ],
}
# "Gloves unless used in theatre" is a condition, not an item.
CONDITION = r"\b(?:unless|except\w*|if|when|where|only|but|not|no|until|exceed\w*|other)\b"


def names(text):
    """ "cataract, knee replacement and kidney stones" as a list."""
    return [name for name in re.split(r",\s*(?:and\s+)?|\s+and\s+", text) if name]


def terms(clauses):
    """Return the terms these clauses print, and the clauses our rules cannot follow."""
    found, unfamiliar = {}, []
    for code, forms in FORMS.items():
        text = " ".join(clauses.get(code, {}).get("text", "").split())
        text = text.casefold().rstrip(". ")
        match = next(filter(None, (re.fullmatch(form, text) for form in forms)), None)
        values = match.groupdict() if match else {}
        lists = " ".join(values.get(key) or "" for key in ("listed", "items"))
        if not match or re.search(CONDITION, lists):
            unfamiliar.append(code)
            continue
        found |= {key: value for key, value in values.items() if value}
    # Section 7 is about paperwork. Any other new clause may change what is payable.
    unfamiliar += [c for c in clauses if c not in FORMS and not c.startswith("7.")]
    for key in ("illness_days", "listed_months", "copay", "from_age"):
        if key in found:
            found[key] = int(found[key].replace(",", ""))
    if "over_age" in found:
        found["from_age"] = int(found.pop("over_age")) + 1
    for key in ("listed", "items"):
        if key in found:
            found[key] = names(found[key])
    return found, unfamiliar


def allowance(limit, insured):
    """Rupees a day from "inr 6,000" or "1% of the sum insured"."""
    value = Fraction(re.search(r"[\d.,]*\d", limit)[0].replace(",", ""))
    return value * insured / 100 if "%" in limit else value


def limits_in_use(policy):
    """Every number these rules took from the policy, with its clause. The model reads the
    same clauses on its own, so an officer can see where the two readers differ."""
    found = policy["terms"]
    printed = {
        "Normal room, per day": ("4.1", found.get("room")),
        "ICU, per day": ("4.1", found.get("icu")),
        "Cataract, per eye": ("4.3", found.get("cataract")),
        "Co-pay": ("6.1", found.get("copay", 0)),
        "Co-pay from age": ("6.1", found.get("from_age")),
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


@lru_cache
def read_file(file, plan, changed):
    data = file.read_bytes()
    clauses = {}
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        for number, page in enumerate(pdf, 1):
            text = " ".join(page.get_text().split())
            for match in re.finditer(
                # A clause ends at the next clause number or section heading, not at a
                # sentence that happens to end in "Section 4."
                r"(?:^| )(\d+\.\d+) (.*?)(?= \d+\.\d+ | \d+\. [A-Z]|$)",
                text,
            ):
                clauses[match[1]] = dict(page=number, text=match[2])
    found, unfamiliar = terms(clauses)
    return dict(
        plan=plan,
        file=file.name,
        sha256=sha256(data).hexdigest(),
        clauses=clauses,
        terms=found,
        unfamiliar=unfamiliar,
    )
