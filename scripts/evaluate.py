"""Run the real reader before opening the scorer's labels. No labels cross into app."""

import argparse
from collections import defaultdict
import json
import statistics
from pathlib import Path
from time import perf_counter

from app import config
from app.core import Core
from app.pipeline import analyze


def evaluate(pack, count, snapshots=None, save=None):
    config.POLICIES = str(pack / "policies")
    client = Core()
    if save:
        save.mkdir(parents=True, exist_ok=True)
    predictions = {}
    owners = {}
    times = defaultdict(list)
    audit, costs = [], []
    for row in json.loads((pack / "claims_index.json").read_text())[:count]:
        key = row["claim_id"]

        def lookup():
            if snapshots:
                return json.loads((snapshots / (key + ".policy")).read_text())
            record = client.policy(row["policy_number"])
            if save:
                (save / (key + ".policy")).write_text(json.dumps(record))
            return record

        start = perf_counter()
        files = ((pack / "claims" / key / name).read_bytes() for name in row["files"])
        result, trace, keys = analyze(
            files,
            lookup,
            owners,
            lambda i, data: None,
            in_network=lambda hospital: row.get("network", True),
        )
        for bill in keys:
            owners.setdefault(bill, key)
        times["end_to_end"].append(perf_counter() - start)
        for metric, elapsed in trace["times"].items():
            times[metric].append(elapsed)
        assert (
            sum(line["payable"] for line in trace["lines"]) == result["payable_amount"]
        )
        assert all(code in trace["policy"]["clauses"] for code in trace["needed"])
        predictions[key] = result
        costs.append(trace["model_inr"])
        audit.append(
            [
                key,
                trace["issues"],
                result["fraud_flags"],
                trace["interpretation"]["state"],
            ]
        )
        print(*audit[-1], flush=True)
    gold = json.loads((pack / "gold_set_20.json").read_text())
    results = score(predictions, gold)
    results.update(
        processed=len(predictions),
        seconds={
            name: {
                "mean": round(statistics.mean(values), 3),
                "p95": round(sorted(values)[-1 - len(values) // 20], 3),
            }
            for name, values in times.items()
        },
        policy_source="snapshot" if snapshots else "SOAP",
        llm_enabled=config.LLM_ENABLED,
        model_inr_per_claim=round(statistics.mean(costs), 3),
        review=audit,
    )
    return results


def score(predictions, gold):
    metrics = defaultdict(lambda: [0, 0, 0])
    decisions = 0
    errors = []
    misses = []
    # Averages hide the mistakes that matter, so each kind is counted on its own.
    risks = dict.fromkeys(
        """incorrect_approvals wrongful_rejections needless_escalations missed_escalations
        overpaid_inr underpaid_inr false_fraud_flags missed_fraud_flags""".split(),
        0,
    )
    for target in gold:
        key = target["claim_id"]
        if key not in predictions:
            continue
        guess = predictions[key]
        decisions += guess["decision"] == target["decision"]
        errors.append(abs(guess["payable_amount"] - target["payable_amount"]))
        asked, due = guess["decision"], target["decision"]
        risks["incorrect_approvals"] += asked == "approve" != due
        risks["wrongful_rejections"] += asked == "reject" != due
        risks["needless_escalations"] += asked == "query" != due
        risks["missed_escalations"] += due == "query" != asked
        if asked != "query":
            # A query pays nothing until an officer decides, so it cannot overpay.
            gap = guess["payable_amount"] - target["payable_amount"]
            risks["overpaid_inr" if gap > 0 else "underpaid_inr"] += abs(gap)
        if "fraud_flags" in target:  # the organiser's 20 labels do not list flags
            flags, planted = set(guess["fraud_flags"]), set(target["fraud_flags"])
            risks["false_fraud_flags"] += len(flags - planted)
            risks["missed_fraud_flags"] += len(planted - flags)
        wrong = []
        for field, value in guess["fields"].items():
            correct = value == target[field]
            counts = metrics[field]
            counts[0] += int(correct)
            counts[1] += int(not correct and value is not None)
            counts[2] += int(not correct)
            if not correct:
                wrong.append(field)
        if wrong or errors[-1] or guess["decision"] != target["decision"]:
            misses.append(
                [key, wrong, errors[-1], guess["decision"], target["decision"]]
            )

    def f1(tp, fp, fn):
        return round(2 * tp / (2 * tp + fp + fn), 4)

    if not any("fraud_flags" in target for target in gold):
        risks["false_fraud_flags"] = risks["missed_fraud_flags"] = "not labelled"

    return dict(
        n=len(errors),
        decision_accuracy=decisions / len(errors),
        payable_mae=statistics.mean(errors),
        payable_exact=errors.count(0),
        f1={k: f1(*v) for k, v in metrics.items()},
        micro=f1(*(sum(v) for v in zip(*metrics.values()))),
        risks=risks,
        misses=misses,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pack", type=Path, default=Path("../data"))
    parser.add_argument("--count", type=int, choices=range(1, 61), default=20)
    parser.add_argument("--snapshots", type=Path)
    parser.add_argument("--save", type=Path, help="keep each policy record here")
    parser.add_argument("--report", type=Path, default=config.STATE / "report.json")
    args = parser.parse_args()
    report = evaluate(args.pack, args.count, args.snapshots, args.save)
    args.report.write_text(json.dumps(report, indent=2))
    print({k: v for k, v in report.items() if k != "review"})
