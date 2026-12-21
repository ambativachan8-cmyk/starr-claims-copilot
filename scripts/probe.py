"""Check an actual running service over HTTP. No database access or guessed poll URLs."""

import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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
        assert set(result) == {"fields", "decision", "payable_amount", "fraud_flags"}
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
            result["decision"],
            result["payable_amount"],
            result["fraud_flags"],
        )
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8011")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--request", type=Path)
    group.add_argument("--local", type=int, choices=range(1, 61))
    args = parser.parse_args()
    if args.request:
        probe(args.base, json.loads(args.request.read_text()))
    else:
        assert args.base == "http://127.0.0.1:8011"
        pack = Path("../data")
        payload = json.loads((pack / "claims_index.json").read_text())[args.local - 1]
        paths = {
            "/" + str(i): pack / "claims" / payload["claim_id"] / name
            for i, name in enumerate(payload["files"])
        }

        class Fixtures(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path not in paths:
                    return self.send_error(404)
                data = paths[self.path].read_bytes()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        with ThreadingHTTPServer(("127.0.0.1", 8012), Fixtures) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            payload.update(
                files=["http://127.0.0.1:8012" + path for path in paths], network=True
            )
            result = probe(args.base, payload)
            assert result["fields"]["total_billed"] and result["payable_amount"] > 0
            server.shutdown()
