"""Bounded local reading. No patient text, money, identity, URLs or free-form instructions."""

import json
import httpx
from app import config
from app.rules import category


def interpret(trace):
    if not config.LLM_ENABLED or not trace["policy"]:
        return {"state": "Local reader off or wording unavailable"}
    clauses = trace["policy"]["clauses"]
    # Give the reader an actual coverage question based on an observed category.
    examples = {
        "excluded": ("attendant charges", "5.1"),
        "linked": ("nursing charges", "4.2"),
        "covered": ("pharmacy", "4.2"),
        "room": ("room rent limit", "4.1"),
    }
    for line in trace["lines"]:
        kind = category(line["label"])
        if (
            kind in examples
            and examples[kind][0].casefold() == line["label"].casefold()
        ):
            item, expected = examples[kind]
            break
    else:
        return {"state": "No supported clause question"}
    choices = {
        "4.1": "Cap room rent at the daily limit",
        "4.2": "Reduce in the room rent proportion"
        if kind == "linked"
        else "Leave this expense unchanged",
        "5.1": "Exclude the listed non-payable item",
    }
    if not choices.keys() <= clauses.keys():
        return {"state": "Policy text incomplete"}
    excerpts = "\n".join(k + " " + clauses[k]["text"] for k in choices)
    question = f"If room rent exceeds the plan limit, how should the officer treat {item}? Choose a supported action with its clause."
    options = {f"{code} {action}": code for code, action in choices.items()}
    schema = {"type": "string", "enum": list(options)}
    try:
        response = httpx.post(
            "http://127.0.0.1:8091/completion",
            json={
                "prompt": f"<|im_start|>user\n{excerpts}\n{question}<|im_end|>\n<|im_start|>assistant\n",
                "json_schema": schema,
                "temperature": 0,
                "seed": 7,
                "n_predict": 32,
            },
            timeout=15,
            trust_env=False,
        )
        answer = json.loads(response.raise_for_status().json()["content"])
        code = options.get(answer)
        if code != expected or item not in clauses[code]["text"].lower():
            return {
                "state": "Model suggestion discarded · citation mismatch",
                "question": question,
            }
        return {
            "state": "Verified against wording",
            "question": question,
            "code": code,
            "answer": choices[code],
            "quote": clauses[code]["text"],
            "page": line["page"],
            "row": line["row"],
        }
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return {"state": "Local reader unavailable · deterministic rules retained"}
