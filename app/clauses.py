"""Local clause reader. A small language model answers one bounded question. When a bill line
matches no rule, which policy treatment fits it?

The model picks one option from a fixed list. The quotation comes from the policy PDF. It
never produces an amount, date or decision, and any line it reads goes to an officer.
Only the expense name reaches it, never a patient identity.
"""

import json

import httpx

from app import config
from app.vocabulary import expense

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


def interpret(bundle, policy):
    """Return a state and readings, each with its source row and a clause to quote."""
    if not config.LLM_ENABLED or not policy:
        return dict(state="Clause reader is off. Rules applied alone", readings=[])
    unknown = {}
    for line in bundle["lines"]:
        if expense(line["label"]) == "unknown":
            unknown.setdefault(line["label"], line)
    if not unknown:
        return dict(state="Every expense matched a rule", readings=[])
    readings = []
    try:
        for label, line in list(unknown.items())[:12]:
            options = [*TREATMENTS, "unsure"]
            choice = ask(TREATMENT_GUIDE, TREATMENT_EXAMPLES, label, options)
            code, meaning = TREATMENTS.get(choice, (None, None))
            if code in policy["clauses"]:
                place = dict(page=line["page"], row=line["row"])
                reading = dict(subject=label, choice=choice, code=code, answer=meaning)
                readings.append(reading | place)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError):
        return dict(state="Clause reader unavailable. Rules applied alone", readings=[])
    return dict(
        state=f"Suggested a clause for {len(readings)} of {len(unknown)} unknown expenses",
        readings=readings,
    )
