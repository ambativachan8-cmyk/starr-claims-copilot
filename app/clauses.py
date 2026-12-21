"""Local clause reader. A small language model answers two bounded questions:

1. A bill line no rule recognises: which policy treatment fits it?
2. The diagnosis: which waiting-period clause applies? This is a second opinion that is
   compared with the rule, so an officer sees when they disagree.

The model picks one option from a fixed list. The quotation comes from the policy PDF. It
never produces an amount, date or decision, and any line it reads goes to an officer.
Only expense names, diagnosis words and policy text reach it, never a patient identity.
"""

import json
import re

import httpx

from app import config
from app.vocabulary import ACCIDENT, SPECIFIC_WAIT, expense

READER = "http://127.0.0.1:8091/v1/chat/completions"
TREATMENTS = {
    "room": ("4.1", "Bed or ward rent, capped per day"),
    "linked": ("4.2", "Professional or theatre fee, reduced with the room rent"),
    "covered": ("4.2", "Medicine, implant, consumable or test, not reduced"),
    "excluded": ("5.1", "Non-payable item"),
}
TREATMENT_GUIDE = (
    "Classify one hospital bill expense. room = bed or ward rent. linked = nursing, "
    "doctor, surgeon, anaesthetist or operation theatre fees. covered = medicines, "
    "implants, consumables or diagnostic tests. excluded = toiletries, attendant or "
    "personal items, paperwork, gloves, telephone, cosmetics. unsure = none of these."
)
TREATMENT_EXAMPLES = [
    ("Ward rent", "room"),
    ("Resident doctor fee", "linked"),
    ("Injection", "covered"),
    ("Towel and comb", "excluded"),
    ("ECG", "covered"),
    ("Theatre charge", "linked"),
    ("Photocopy charge", "excluded"),
    ("Health camp donation", "unsure"),
]
WAITS = {
    "specific": ("3.2", "Listed treatment, payable after 24 months"),
    "accident": ("3.1", "Accident, no initial waiting period"),
    "illness": ("3.1", "Illness, payable after the first 30 days"),
}
WAIT_GUIDE = (
    "Classify the reason for a hospital stay. specific = cataract, inguinal hernia, knee "
    "replacement, hysterectomy or kidney stones, under any medical name. accident = an "
    "injury from an accident. illness = anything else."
)
WAIT_EXAMPLES = [
    ("Cataract, left eye", "specific"),
    ("Malaria", "illness"),
    ("Bike accident injury", "accident"),
    ("Nephrolithiasis", "specific"),
    ("Appendicitis", "illness"),
]


def ask(guide, examples, question, options):
    messages = [dict(role="system", content=guide)]
    for example, choice in examples:
        messages += [
            dict(role="user", content=example),
            dict(role="assistant", content=json.dumps(choice)),
        ]
    messages.append(dict(role="user", content=question))
    response = httpx.post(
        READER,
        json=dict(
            messages=messages,
            temperature=0,
            seed=7,
            max_tokens=12,
            response_format=dict(
                type="json_schema",
                json_schema=dict(schema=dict(type="string", enum=options)),
            ),
            chat_template_kwargs=dict(enable_thinking=False),
        ),
        timeout=20,
        trust_env=False,
    )
    content = response.raise_for_status().json()["choices"][0]["message"]["content"]
    answer = json.loads(content)
    return answer if answer in options else None


def rule_wait(clinical):
    if re.search(SPECIFIC_WAIT, clinical, re.I):
        return "specific"
    return "accident" if re.search(ACCIDENT, clinical, re.I) else "illness"


def interpret(bundle, policy):
    """Return a state and readings, each with its source row and a clause to quote."""
    if not config.LLM_ENABLED or not policy:
        return dict(state="Clause reader is off. Rules applied alone", readings=[])
    readings = []

    def add(subject, treatments, choice, source, **extra):
        code, meaning = treatments[choice]
        if code in policy["clauses"]:
            position = dict(page=source["page"], row=source["row"])
            readings.append(
                dict(subject=subject, choice=choice, code=code, answer=meaning)
                | position
                | extra
            )

    try:
        unknown = {}
        for line in bundle["lines"]:
            if expense(line["label"]) == "unknown":
                unknown.setdefault(line["label"], line)
        for label, line in list(unknown.items())[:12]:
            options = [*TREATMENTS, "unsure"]
            choice = ask(TREATMENT_GUIDE, TREATMENT_EXAMPLES, label, options)
            if choice in TREATMENTS:
                add(label, TREATMENTS, choice, line, about="expense")
        diagnosis = bundle["chosen"].get("diagnosis")
        if diagnosis:
            words = diagnosis["value"]
            choice = ask(WAIT_GUIDE, WAIT_EXAMPLES, words, list(WAITS))
            if choice:
                agrees = choice == rule_wait(bundle["clinical"])
                add(words, WAITS, choice, diagnosis, about="diagnosis", agrees=agrees)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError):
        return dict(state="Clause reader unavailable. Rules applied alone", readings=[])
    return dict(state=f"{len(readings)} clause question(s) answered", readings=readings)
