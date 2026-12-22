"""Prove the clause reader works, and save its readings before the first claim arrives.

Needs the model, local or hosted. `python -m scripts.check_reader --reworded` also asks about clauses
written in other words, some with a changed limit, that no Starr policy contains.
"""

import argparse
from pathlib import Path
from time import perf_counter

from app import config
from app.clauses import read_limit, read_wording
from app.policy import wording

# (limit, clause in other words, right answer). None means "it depends", which one number
# cannot express, so any answer counts as wrong.
REWORDED = [
    ("Co-pay", "The insured person shall bear fifteen per cent of each claim.", 15),
    ("Co-pay", "A co-payment of 15% applies when the insured is aged 61 or above.", 15),
    ("Co-pay", "Those who have completed sixty-one years bear 10% of the claim.", 10),
    ("Co-pay", "Co-payment is waived for all members under this plan.", 0),
    (
        "Co-pay",
        "A co-payment of 20% applies to claims outside the network. "
        "Claims from network hospitals attract 5%.",
        None,
    ),
    ("Co-pay from age", "A co-payment of 10% applies from the age of 65.", 65),
    ("Co-pay from age", "Those who have completed sixty-one years bear 10%.", 61),
    (
        "Normal room, per day",
        "Ward rent is paid up to Rs 4,000 daily, and intensive care up to Rs 9,000.",
        4000,
    ),
    (
        "ICU, per day",
        "Ward rent is paid up to Rs 4,000 daily, and intensive care up to Rs 9,000.",
        9000,
    ),
    (
        "ICU, per day",
        "Room rent is payable up to 2% of the sum insured per day for a normal room "
        "and 4% of the sum insured per day for ICU.",
        4,
    ),
    ("Cataract, per eye", "Each cataract eye has a ceiling of Rs 45,000.", 45000),
    ("Wait for illness", "Illness in the first 60 days of cover is not payable.", 60),
    ("Wait for illness", "No illness is payable in the first thirty days.", 30),
    ("Wait for listed treatments", "Cataract is payable only after 36 months.", 36),
    ("Wait for listed treatments", "Cataract is covered after two years.", 24),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reworded", action="store_true")
    options = parser.parse_args()
    failures = 0
    for file in sorted(Path(config.POLICIES).glob("*_policy_wording.pdf")):
        plan = file.name.split("_")[0].upper()
        start = perf_counter()
        for limit in read_wording(wording(config.POLICIES, plan)):
            found = limit["found"]
            same = bool(found) and found["value"] == limit["held"]
            failures += not same
            print(
                "ok   " if same else "CHECK",
                f"{plan} §{limit['code']} {limit['subject']}: rule {limit['held']},",
                f"model {found['value']} “{found['quote']}”"
                if found
                else "no evidence",
            )
        print(f"      {perf_counter() - start:.1f} s")
    if options.reworded:
        right = dropped = 0
        for subject, text, answer in REWORDED:
            found = read_limit(subject, text)
            right += bool(found) and found["value"] == answer
            dropped += found is None
            if not found or found["value"] != answer:
                print(f"      {subject}, wanted {answer}: {found} · {text}")
        wrong = len(REWORDED) - right - dropped
        print(f"Reworded: {right} right, {dropped} dropped by the check, {wrong} wrong")
    raise SystemExit(1 if failures else 0)


if __name__ == "__main__":
    main()
