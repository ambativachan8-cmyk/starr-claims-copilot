"""Check an actual running service over HTTP. No database access or guessed poll URLs."""

import argparse
import json
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import urlsplit
import httpx


def probe(base, payload):
    with httpx.Client(timeout=20, trust_env=False) as client:
        start = monotonic()
        response = client.post(base + "/api/eval/claims", json=payload)
        accepted = response.raise_for_status().json()
        assert set(accepted) == {"status_url"}
        url = accepted["status_url"]
        assert urlsplit(url)[:2] == urlsplit(base)[:2]
        print("POST", response.status_code, "→", url, flush=True)
        statuses = []
        while monotonic() - start < 240:
            body = client.get(url).raise_for_status().json()
            assert set(body) == {"status", "result"}
            if not statuses or body["status"] != statuses[-1]:
                statuses.append(body["status"])
                print("GET", statuses[-1], round(monotonic() - start, 2), flush=True)
            if body["status"] in ["ready", "failed"]:
                break
            assert body["status"] in ["queued", "processing"]
            sleep(0.3)
        assert body["status"] == "ready"
        result = body["result"]
        assert set(result) == {
            "fields",
            "decision",
            "payable_amount",
            "fraud_flags",
            "claim_type",
        }
        assert result["claim_type"] in {"inpatient", "daycare"}
        assert set(result["fields"]) == {
            "patient_name",
            "admission_date",
            "discharge_date",
            "diagnosis",
            "total_billed",
        }
        assert result["decision"] in {"query", "approve", "reject", "partial"}
        assert set(result["fraud_flags"]) <= {
            "duplicate_bill",
            "impossible_dates",
            "total_mismatch",
            "name_age_mismatch",
        }
        assert client.post(base + "/api/eval/claims", json=payload).json() == accepted
        print(
            "Replay stable",
            result["claim_type"],
            result["decision"],
            result["payable_amount"],
            result["fraud_flags"],
        )
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8011")
    parser.add_argument("--request", type=Path, required=True)
    args = parser.parse_args()
    probe(args.base, json.loads(args.request.read_text()))
