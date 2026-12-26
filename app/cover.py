"""Is this stay covered at all? Waiting periods, exclusions, and what an officer must check."""

import re
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

from app.vocabulary import (
    ABOUT_EYES,
    ACCIDENT,
    CATARACT,
    EXCLUDED_CARE,
    LENS_BILLED,
    LENS_SURGERY,
    PAST,
    SUGGESTS_EXCLUDED,
    listed_treatments,
    treats_listed,
)

DENIALS = {
    "3.1": "Illness within {illness_days} days of cover starting on {start}",
    "3.2": "This treatment is covered only {listed_months} months after {start}",
    "5.2": "This kind of treatment is excluded",
}


def anniversary(day, **later):
    """The same date some months or years later. 29 February comes round on 1 March in a
    year without one, so nobody turns 61, and no wait ends, a day early."""
    then = day + relativedelta(**later)
    return then if then.day == day.day else then + timedelta(days=1)


def eligibility(fields, clinical, member, terms, narrative=""):
    """Return the clause that denies the whole claim, if any, and age at admission."""
    if not member or not fields["admission_date"]:
        return None, None
    at = date.fromisoformat(fields["admission_date"])
    born = date.fromisoformat(member["DateOfBirth"])
    age = at.year - born.year
    age -= at < anniversary(born, years=age)
    if not fields["diagnosis"]:
        return None, age  # the co-pay still applies
    start = date.fromisoformat(member["FirstPolicyStartDate"])
    if re.search(EXCLUDED_CARE, without_denials(clinical), re.I):
        return "5.2", age
    # "No history of accident" is not evidence of one.
    positive = re.sub(r"\bno\b[^.·]*", "", f"{clinical} . {narrative}", flags=re.I)
    new = at < start + relativedelta(days=terms.get("illness_days", 0))
    if new and not re.search(ACCIDENT, positive, re.I):
        return "3.1", age
    if at < wait_ends(member, terms) and listed_treatments(clinical, terms):
        return "3.2", age
    return None, age


def wait_ends(member, terms):
    """The day from which the treatments listed in clause 3.2 are covered."""
    start = date.fromisoformat(member["FirstPolicyStartDate"])
    return anniversary(start, months=terms.get("listed_months", 0))


def second_opinion(care, denied, fields, clinical, member, terms):
    """Points where the model's reading of the treatment differs from the rules."""
    if not member or not fields["admission_date"]:
        return []
    at = date.fromisoformat(fields["admission_date"])
    start = date.fromisoformat(member["FirstPolicyStartDate"])
    waiting = at < wait_ends(member, terms)
    if denied == "3.2" and not treats_listed(clinical, terms["listed"]):
        # A past or doubtful mention must not reject a claim, whoever read it.
        return ["Check clause 3.2: the listed treatment may be past or ruled out"]
    if care is None:
        return []
    read = None
    if "5.2" in care:
        read = "5.2"
    elif (
        at < start + relativedelta(days=terms.get("illness_days", 0))
        and "3.1" not in care
    ):
        read = "3.1"
    elif waiting and "3.2" in care:
        read = "3.2"
    points = []
    words = care.get(read or denied) or {}
    if read != denied or (read == "3.2" and not words["policy"]):
        why = "the model reads this treatment differently from the rules"
        if words.get("record"):
            why = f"the model reads “{words['record']}”"
            if words["policy"]:
                why += f", the policy says “{words['policy']}”"
        points.append(f"Check clause {read or denied}: {why}")
    listed = care.get("3.2", {}).get("policy") or ""
    if re.search(CATARACT, listed, re.I) and not re.search(CATARACT, clinical, re.I):
        points.append("Check clause 4.3: the model reads this as cataract surgery")
    return points


def unchecked_wait(fields, member, terms):
    """The hosted model was expected and did not answer, so a listed treatment written in
    other words could slip through the waiting period of clause 3.2."""
    if not member or not fields["admission_date"]:
        return []
    if date.fromisoformat(fields["admission_date"]) >= wait_ends(member, terms):
        return []
    return ["Check clause 3.2: the model could not be reached to read this treatment"]


def mentioned_wait(fields, clinical, member, terms, narrative):
    """A clause 3.2 condition appears outside the diagnosis and procedure, and not as past
    history. The procedure label may be unreadable, so neither pay nor deny on it."""
    if not member or not fields["admission_date"]:
        return False
    early = date.fromisoformat(fields["admission_date"]) < wait_ends(member, terms)
    return bool(
        early
        and any(
            listed_treatments(row, terms) and not re.search(PAST, row, re.I)
            for row in narrative.split("·")
        )
        and not listed_treatments(clinical, terms)
    )


def short_stay(bundle):
    """What to check under clause 1.1 when the printed times prove a stay of one night to be
    under 24 hours. A missing or unclear time proves nothing, so nothing changes."""
    dates = [bundle["fields"][key] for key in ("admission_date", "discharge_date")]
    if not all(dates):
        return None
    first, last = map(date.fromisoformat, dates)
    if last - first != timedelta(days=1):
        return None
    # Each reader's own times, and then the times of both: one may have lost the discharge time.
    clocks = [*zip(*bundle.get("clocks", []))]
    reads = [[time for page in read for time in page] for read in clocks]
    both = list(dict.fromkeys([*bundle.get("times", []), *sum(reads, [])]))
    return next(filter(None, (under_a_day(dates, read) for read in [*reads, both])), None)


def under_a_day(dates, times):
    # "09:30" is the morning when another time here, such as 18:20, uses the 24-hour clock.
    whole_day = any(clock == "24" for *_, clock in times)
    came, left = (
        [(at, clock) for field, day, at, clock in times if field == name and day in (None, value)]
        for name, value in zip(("admission_date", "discharge_date"), dates)
    )
    if not came or not left or any(not clock and not whole_day for _, clock in came + left):
        return None
    # Two pages may print different times. Take the longest stay they allow.
    start, end = min(at for at, _ in came), max(at for at, _ in left)
    if end >= start:
        return None
    hours, minutes = divmod(24 * 60 + end - start, 60)
    return (
        f"Check clause 1.1: hospitalisation needs 24 hours in a row. The printed times, "
        f"{start // 60:02}:{start % 60:02} to {end // 60:02}:{end % 60:02} the next day, "
        f"show {hours} h {minutes:02} min"
    )


def unnamed_cataract(bundle):
    """A lens operation in papers whose diagnosis and procedure never say cataract. Clauses 3.2
    and 4.3 may both apply, and the model misses it too, so an officer has to look."""
    if re.search(CATARACT, bundle["clinical"], re.I):
        return False
    told = [row for row in bundle.get("narrative", "").split("·") if not re.search(PAST, row, re.I)]
    story = without_denials(" · ".join([bundle["clinical"], *told]))
    if re.search(LENS_SURGERY, story, re.I):
        return True
    # A knee bill may print a row "Implants and lenses".
    billed = " · ".join(line["label"] for line in bundle["lines"])
    return bool(re.search(ABOUT_EYES, story, re.I) and re.search(LENS_BILLED, billed, re.I))


def without_denials(text):
    """Leave out what the record says did not happen, as in "no attempt at self-harm"."""
    return re.sub(r"\b(?:no|not|denies)\b[^.·]*", "", text, flags=re.I)


def check_cover(bundle, member, terms, reading):
    """Return the clause that denies the whole claim, the age at admission, and every point
    about the treatment that an officer must check."""
    fields = bundle["fields"]
    clinical, narrative = bundle["clinical"], bundle.get("narrative", "")
    denied, age = eligibility(fields, clinical, member, terms, narrative)
    issues = second_opinion(reading.get("care"), denied, fields, clinical, member, terms)
    if reading.get("unchecked") and not denied:
        issues += unchecked_wait(fields, member, terms)
    if not denied and mentioned_wait(fields, clinical, member, terms, narrative):
        issues.append(
            f"Check the {terms['listed_months']}-month condition mentioned in the "
            "discharge summary"
        )
    if (
        not denied
        and member
        and fields["admission_date"]
        and "cataract" in terms.get("listed", ())
        and date.fromisoformat(fields["admission_date"]) < wait_ends(member, terms)
        and unnamed_cataract(bundle)
    ):
        issues.append("Check clause 3.2: a lens operation is usually for a cataract")
    present = [row for row in narrative.split("·") if not re.search(PAST, row, re.I)]
    early, _ = eligibility(fields, clinical, member, terms, " · ".join(present))
    if not denied and early == "3.1":
        issues.append("Check clause 3.1: the accident named may be an old one")
    if denied == "3.1" and re.search("fracture", clinical, re.I):
        issues.append("Check clause 3.1: a bone weakened by disease may still break in an accident")
    # The diagnosis may be unreadable while the history still names excluded care.
    told = without_denials(narrative)
    if denied != "5.2" and re.search(EXCLUDED_CARE, told, re.I):
        issues.append("Check the 5.2 exclusion mentioned in the discharge summary")
    elif not denied:
        story = f"{without_denials(clinical)} · {told}"
        if hint := re.search(SUGGESTS_EXCLUDED, story, re.I):
            issues.append(f"Check the 5.2 exclusion, the record says “{hint[0]}”")
    return denied, age, issues
