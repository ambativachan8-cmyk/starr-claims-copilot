"""Clause reader. A language model does two bounded jobs.

1. It reads every limit out of the policy wording and quotes the words it relied on. Code
   drops a quote that is not in the PDF, then compares the number with the rule in use.
2. When a bill line matches no rule, it picks the policy treatment from a fixed list, and
   the line goes to an officer.

It never produces a payable amount, a date or a decision. Only policy text and expense
names reach it, never a patient identity.
"""

import json
import re
from hashlib import sha256
from time import sleep

import httpx

from app import config
from app.rules import limits_in_use, rupees
from app.vocabulary import expense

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

LIMIT_QUESTIONS = {
    "Normal room, per day": "For a normal room, what is the daily room rent limit?",
    "ICU, per day": "For ICU, what is the daily room rent limit?",
    "Cataract, per eye": "What is the cataract limit per eye?",
    "Co-pay": "What co-payment percentage does the insured pay? Answer 0% if none.",
    "Co-pay from age": "From what age does the co-payment apply? Answer 0 if it applies "
    "at every age or there is none.",
    "Wait for illness": "How many days is the waiting period?",
    "Wait for listed treatments": "How many months is the waiting period?",
}
LIMIT_GUIDE = (
    "Read the insurance clause and answer the question. Quote the exact words, then give "
    "the number and its unit."
)
# Invented clauses. None of these numbers appears in a Starr policy.
LIMIT_EXAMPLES = [
    (
        "Clause: Ambulance charges are payable up to INR 2,500 per trip.\n"
        "Question: What is the ambulance limit per trip?",
        dict(quote="up to INR 2,500 per trip", value=2500, unit="rupees"),
    ),
    (
        "Clause: Room rent is payable up to 3% of the sum insured per day for a deluxe "
        "room and 4% of the sum insured per day for a suite.\n"
        "Question: What is the daily limit for a suite?",
        dict(
            quote="4% of the sum insured per day for a suite", value=4, unit="percent"
        ),
    ),
    (
        "Clause: A deductible of 5% applies to every claim.\nQuestion: From what age does "
        "the deductible apply? Answer 0 if it applies at every age or there is none.",
        dict(quote="applies to every claim", value=0, unit="none"),
    ),
    (
        "Clause: Members aged seventy or older pay a deductible of twelve per cent.\n"
        "Question: From what age does the deductible apply? Answer 0 if it applies at "
        "every age or there is none.",
        dict(quote="aged seventy or older", value=70, unit="years"),
    ),
    (
        "Clause: No deductible is charged.\nQuestion: What deductible percentage does the "
        "insured pay? Answer 0% if none.",
        dict(quote="No deductible is charged", value=0, unit="percent"),
    ),
]
# "10%" is never the answer to a question about age.
LIMIT_UNITS = {
    "Normal room, per day": ("percent", "rupees"),
    "ICU, per day": ("percent", "rupees"),
    "Cataract, per eye": ("rupees",),
    "Co-pay": ("percent",),
    "Co-pay from age": ("years",),
    "Wait for illness": ("days",),
    "Wait for listed treatments": ("months",),
}
UNITS = ["percent", "rupees", "days", "months", "years", "none"]
LIMIT_ANSWER = dict(
    type="object",
    properties=dict(
        quote=dict(type="string", maxLength=90),
        value=dict(type="integer"),
        unit=dict(type="string", enum=UNITS),
    ),
    required=["quote", "value", "unit"],
)


# (input, output) tokens of every call since the claim started. The worker runs one claim
# at a time. An officer's question answered meanwhile is counted with it.
SPENT = []


def cost_inr():
    read, written = (sum(column) for column in zip((0, 0), *SPENT))
    return (
        read * config.READER_INPUT_INR + written * config.READER_OUTPUT_INR
    ) / 1_000_000


def ask(guide, examples, question, schema, max_tokens=80, timeout=20):
    """Ask any server that speaks the OpenAI chat format, on this machine or hosted."""
    messages = [dict(role="system", content=guide)]
    for example, choice in examples:
        messages += [
            dict(role="user", content=example),
            dict(role="assistant", content=json.dumps(choice)),
        ]
    messages.append(dict(role="user", content=question))
    body = dict(messages=messages, temperature=0, max_tokens=max_tokens)
    headers = {}
    if config.READER_MODEL:
        # Hosted models may ignore a schema, so code checks the shape of every answer.
        body.update(model=config.READER_MODEL)
        headers = dict(Authorization=f"Bearer {config.READER_KEY}")
    else:
        shape = dict(type="json_schema", json_schema=dict(schema=schema))
        body.update(seed=7, response_format=shape)
        body.update(chat_template_kwargs=dict(enable_thinking=False))
    for attempt in range(3):
        response = httpx.post(
            config.READER_URL + "/v1/chat/completions",
            json=body,
            headers=headers,
            timeout=timeout,
            trust_env=False,
        )
        if response.status_code not in (429, 503) or attempt == 2:
            break
        sleep(2**attempt)
    reply = response.raise_for_status().json()
    usage = reply.get("usage") or {}
    SPENT.append((usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)))
    return decode(reply["choices"][0]["message"]["content"], schema)


def decode(content, schema):
    """Read the JSON in a reply, with or without a code fence around it."""
    text = re.sub(r"^\s*```(?:json)?|```\s*$", "", content.strip()).strip()
    if "enum" in schema:
        choice = text.strip('"')
        if choice not in schema["enum"]:
            raise ValueError("Answer is not one of the options")
        return choice
    answer = json.loads(text)
    if any(key not in answer for key in schema.get("required", [])):
        raise ValueError("Answer is missing a key")
    return answer


def read_limit(subject, text):
    """The model's number and quote for one limit, or None when the evidence fails."""
    question = f"Clause: {text}\nQuestion: {LIMIT_QUESTIONS[subject]}"
    answer = ask(LIMIT_GUIDE, LIMIT_EXAMPLES, question, LIMIT_ANSWER)
    quote, value = " ".join(answer["quote"].split()).rstrip("."), answer["value"]
    printed = [int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", quote)]
    # Whole words only, so "0" is not found inside "20%".
    if not quote or not re.search(rf"(?<!\w){re.escape(quote)}(?!\w)", text, re.I):
        return None
    if value and answer["unit"] not in LIMIT_UNITS[subject]:
        return None
    # "fifteen per cent" has no digits to compare. A quoted digit must be the answer.
    if value and printed and value not in printed:
        return None
    return dict(value=value, quote=quote)


def shown(subject, value):
    """1 becomes 1%, 40000 becomes ₹40,000 and 30 becomes 30 days."""
    units = LIMIT_UNITS[subject]
    if "rupees" in units and value > 100:
        return rupees(value)
    return f"{value}%" if "percent" in units else f"{value} {units[0]}"


def read_wording(policy):
    """Read each limit once per policy wording and keep the result beside the claims."""
    rules = limits_in_use(policy["plan"])
    # Another model or another question must read the wording afresh.
    questions = repr(
        (config.READER_MODEL, LIMIT_GUIDE, LIMIT_EXAMPLES, LIMIT_QUESTIONS, rules)
    )
    key = sha256((policy["sha256"] + questions).encode()).hexdigest()[:24]
    saved = config.STATE / f"wording-{key}.json"
    if saved.exists():
        return json.loads(saved.read_text(encoding="utf8"))
    limits = []
    for subject, (code, held) in rules.items():
        clause = policy["clauses"][code]
        found = read_limit(subject, clause["text"])
        limit = dict(subject=subject, code=code, page=clause["page"])
        limit.update(held=held, rule=shown(subject, held), found=found)
        if found:
            limit["model"] = shown(subject, found["value"])
        limits.append(limit)
    saved.write_text(json.dumps(limits), encoding="utf8")
    return limits


def interpret(bundle, policy):
    """Return what the model read, with the clause behind each reading."""
    if not config.LLM_ENABLED or not policy:
        return dict(state="Clause reader is off. Rules applied alone", readings=[])
    limits = []
    try:
        if "sha256" in policy:
            limits = read_wording(policy)
        treatments = interpret_unknown(bundle, policy)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError, OSError):
        state = "Clause reader unavailable. Rules applied alone"
        return dict(state=state, readings=[], limits=limits)
    if limits:
        same = sum(
            bool(l["found"] and l["found"]["value"] == l["held"]) for l in limits
        )
        treatments["state"] = (
            f"{same} of {len(limits)} policy limits read by the model match the rules. "
            + treatments["state"]
        )
    return treatments | dict(limits=limits)


def interpret_unknown(bundle, policy):
    """Suggest a treatment for each expense that no rule recognises."""
    unknown = {}
    for line in bundle["lines"]:
        if expense(line["label"]) == "unknown":
            unknown.setdefault(line["label"], line)
    if not unknown:
        return dict(state="Every expense matched a rule", readings=[])
    readings = []
    options = dict(type="string", enum=[*TREATMENTS, "unsure"])
    for label, line in list(unknown.items())[:12]:
        choice = ask(TREATMENT_GUIDE, TREATMENT_EXAMPLES, label, options)
        code, meaning = TREATMENTS.get(choice, (None, None))
        if code in policy["clauses"]:
            place = dict(page=line["page"], row=line["row"])
            reading = dict(subject=label, choice=choice, code=code, answer=meaning)
            readings.append(reading | place)
    return dict(
        state=f"Suggested a clause for {len(readings)} of {len(unknown)} unknown expenses",
        readings=readings,
    )
