"""Bounded local reading. Only policy excerpts and a fixed category question leave the worker."""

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
        "room": ("room rent", "4.1"),
    }
    for line in sorted(
        trace["lines"], key=lambda line: category(line["label"]) == "room"
    ):
        kind = category(line["label"])
        if (
            kind in examples
            and examples[kind][0].casefold() == line["label"].casefold()
        ):
            item, expected = examples[kind]
            break
    else:
        return {"state": "No supported clause question"}
    # Both treatments under 4.2 remain possible. The verifier checks action AND clause.
    actions = {
        "room": ("4.1", "Cap room rent at the daily limit"),
        "linked": ("4.2", "Reduce in the room rent proportion"),
        "covered": ("4.2", "Leave this expense unchanged"),
        "excluded": ("5.1", "Exclude the listed non-payable item"),
    }
    numbers = ("4.1", "4.2", "5.1")
    if not set(numbers) <= clauses.keys():
        return {"state": "Policy text incomplete"}
    excerpts = "\n".join(k + " " + clauses[k]["text"] for k in numbers)
    question = f"If room rent exceeds the plan limit, how should the officer treat {item}? Choose a supported action with its clause."
    options = {f"{code} {action}": key for key, (code, action) in actions.items()}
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
        selected = options.get(answer)
        code = actions[selected][0] if selected else None
        if (
            selected != kind
            or code != expected
            or item not in clauses[code]["text"].lower()
        ):
            return {
                "state": "Model suggestion discarded · citation mismatch",
                "question": question,
            }
        return {
            "state": "Verified against wording",
            "question": question,
            "code": code,
            "answer": actions[selected][1],
            "quote": clauses[code]["text"],
            "page": line["page"],
            "row": line["row"],
        }
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return {"state": "Local reader unavailable · deterministic rules retained"}
