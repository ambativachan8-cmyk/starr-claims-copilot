"""Which rules apply to a claim. Its admission date decides, never the day it is read. So a
claim of 2026 that is still in the queue in 2027 keeps the rules of 2026.

The next change of rules is one more entry in RULEBOOKS."""

import re
from dataclasses import dataclass, field
from datetime import date

from app.vocabulary import DAY_CARE_ILLNESS, DAY_CARE_TREATMENT, SURGERY

REQUEST = "Client's change request, for admissions from 1 Jan 2027"


@dataclass(frozen=True)
class Rulebook:
    name: str
    starts: date
    day_care: bool = False  # whether day-care claims are a type of their own
    outside: int = 0  # extra co-pay in percent at a hospital outside the network
    most: int = 100  # the two co-pays together never pass this
    clauses: dict = field(default_factory=dict)


RULEBOOKS = [
    Rulebook("2026", date.min),
    Rulebook(
        "2027",
        date(2027, 1, 1),
        day_care=True,
        outside=15,
        most=30,
        clauses={
            "2027.1": dict(
                source=REQUEST,
                text="Day care is a treatment finished in under 24 hours that is paid without "
                "the 24-hour rule: cataract surgery, dialysis, chemotherapy, lithotripsy, "
                "tonsillectomy and endoscopic procedures. A claim is day care when the "
                "discharge summary says so, or when admission and discharge are on the same "
                "date. The room limit and its proportionate deduction do not apply. "
                "Non-payable items, waiting periods, the cataract sub-limit and co-pay do.",
            ),
            "2027.2": dict(
                source=REQUEST,
                text="A claim from a hospital outside the network carries a 15% co-pay, after "
                "all other deductions, on top of any age co-pay, and never above 30% in total.",
            ),
        },
    ),
]


def rules_on(admission):
    """The newest rulebook that had started on this ISO date. Without a date it is the oldest,
    and an officer has to settle the date anyway."""
    if not admission:
        return RULEBOOKS[0]
    day = date.fromisoformat(admission)
    return [book for book in RULEBOOKS if book.starts <= day][-1]


def is_day_care(bundle):
    first, last = (bundle["fields"][key] for key in ("admission_date", "discharge_date"))
    return bundle.get("says_day_care", False) or bool(first) and first == last


def long_stay(bundle):
    """Whether the dates or the billed room days show more than one night."""
    first, last = (bundle["fields"][key] for key in ("admission_date", "discharge_date"))
    days = [room["days"] for room in bundle["rooms"] if "days" in room]
    days += [round(line["amount"] / line["rate"]) for line in bundle["lines"] if line.get("rate")]
    if first and last:
        days.append((date.fromisoformat(last) - date.fromisoformat(first)).days)
    return max(days, default=0) > 1


def names_day_care(bundle):
    """Whether the papers name one of the client's day-care treatments. The illness alone, such
    as kidney stones, is enough when the summary says day care or the bill has an operation."""
    labels = " · ".join(line["label"] for line in bundle["lines"])
    told = f"{bundle['clinical']} · {bundle.get('narrative', '')} · {labels}"
    if re.search(DAY_CARE_TREATMENT, told, re.I):
        return True
    treated = bundle.get("says_day_care") or re.search(SURGERY, labels, re.I)
    return bool(treated and re.search(DAY_CARE_ILLNESS, bundle["clinical"], re.I))


def copays(book, percent, in_network):
    """The co-pay of the plan and the one for the hospital, added up: (total, words, codes)."""
    if in_network is not False or not book.outside:
        return percent, None, ["6.1"]
    # The ceiling is for the sum of the two. It never lowers what the plan alone asks.
    total = max(percent, min(percent + book.outside, book.most))
    if not percent:
        return total, f"Co-pay {total}% outside the network", ["2027.2"]
    words = f"Co-pay {total}%: {percent}% of the plan and {book.outside}% outside the network"
    if percent + book.outside > total:
        words += f", held to {total}%"
    return total, words, ["6.1", "2027.2"]
