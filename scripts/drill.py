"""Failure drill. Runs the real service against a stand-in core that is slow, busy, forgets
sessions and loses one receipt. Never contacts the real core.

python -m scripts.drill --snapshots DIRECTORY   (saved GetPolicy records, see README)
"""

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler
from http.server import ThreadingHTTPServer
from pathlib import Path
from time import monotonic, sleep

import httpx
import pymupdf

DESK, CORE, FILES = 8030, 8031, 8032
BASE = f"http://127.0.0.1:{DESK}"


class StandInCore(BaseHTTPRequestHandler):
    members, decisions, deliveries = {}, {}, []
    calls = 0
    session = None

    def log_message(self, *_):
        pass

    def do_POST(self):
        core = StandInCore
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        field = dict(re.findall(r"<(\w+)>([^<]*)</", body))
        operation = self.headers["SOAPAction"]
        core.calls += 1
        sleep(0.4)
        if core.calls % 7 == 0:
            return self.reply(faultstring="SYSTEM_BUSY")
        if operation == "Login":
            core.session = secrets.token_hex(8)
            return self.reply(SessionToken=core.session)
        if core.calls % 11 == 0:
            core.session = None
        if field["SessionToken"] != core.session:
            return self.reply(faultstring="SESSION_EXPIRED")
        if operation == "GetPolicy":
            return self.reply(**core.members[field["PolicyNumber"]])
        if operation == "SubmitClaimDecision":
            core.deliveries.append(field["RequestId"])
            saved = core.decisions.setdefault(field["RequestId"], field)
            if len(core.deliveries) == 1:
                return self.connection.close()  # recorded, but the receipt is lost
            return self.reply(ReferenceNumber="R" + saved["RequestId"][:8])
        saved = [d for d in core.decisions.values() if d["ClaimId"] == field["ClaimId"]]
        self.reply(
            Status="DECIDED",
            ReferenceNumber="R" + saved[-1]["RequestId"][:8],
            PayableAmount=saved[-1]["PayableAmount"],
        )

    def reply(self, **fields):
        inner = "".join(f"<{name}>{value}</{name}>" for name, value in fields.items())
        data = f"<Envelope><Body>{inner}</Body></Envelope>".encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class QuietFiles(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


def start_service(state, password):
    settings = dict(
        STARR_STATE=str(state),
        CORE_URL=f"http://127.0.0.1:{CORE}/core",
        LOCAL_FIXTURES=f"http://127.0.0.1:{FILES}",
        PUBLIC_BASE_URL="",
        DATABASE_URL="",
        EVAL_HOOK_ENABLED="true",
        SOAP_WRITES="true",
        SOAP_USER="drill",
        SOAP_PASSWORD="drill",
        OFFICER_PASSWORD=password,
    )
    command = "uvicorn app.main:app --no-access-log --log-level warning --port"
    process = subprocess.Popen(
        [sys.executable, "-m", *command.split(), str(DESK)], env=os.environ | settings
    )
    for _ in range(150):
        try:
            httpx.get(BASE + "/health", trust_env=False).raise_for_status()
            return process
        except httpx.HTTPError:
            sleep(0.2)
    raise SystemExit("Service did not start")


def long_document(folder, target, pages):
    """Repeat a claim's own pages. Copies must count once, so the answer must not move."""
    with pymupdf.open() as document:
        while len(document) < pages:
            for file in sorted(folder.iterdir()):
                with pymupdf.open(file) as part:
                    data = part.convert_to_pdf() if not part.is_pdf else part.tobytes()
                with pymupdf.open(stream=data, filetype="pdf") as part:
                    document.insert_pdf(part)
        document.select(range(pages))
        document.save(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", type=Path, default=Path("../data"))
    parser.add_argument("--snapshots", type=Path, required=True)
    args = parser.parse_args()
    claims = {
        row["claim_id"]: row
        for row in json.loads((args.pack / "claims_index.json").read_text())
    }
    for claim_id, row in claims.items():
        record = json.loads((args.snapshots / f"{claim_id}.policy").read_text())
        StandInCore.members[row["policy_number"]] = record
    client = httpx.Client(timeout=30, trust_env=False)

    def request(claim_id, files=None):
        row = claims[claim_id]
        links = files or [f"claims/{claim_id}/{name}" for name in row["files"]]
        return dict(
            claim_id=claim_id if not files else claim_id + "-LONG",
            policy_number=row["policy_number"],
            files=[f"http://127.0.0.1:{FILES}/{link}" for link in links],
            network=True,
        )

    def post(payload):
        reply = client.post(BASE + "/api/eval/claims", json=payload)
        return reply.raise_for_status().json()["status_url"]

    def wait(url, limit=300):
        start = monotonic()
        while monotonic() - start < limit:
            body = client.get(url).json()
            if body["status"] in ("ready", "failed"):
                return body, monotonic() - start
            sleep(0.2)
        raise SystemExit("Timed out waiting for " + url)

    def check(name, passed, detail=""):
        print("PASS" if passed else "FAIL", "·", name, "·", detail, flush=True)
        results.append(passed)

    results = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        root = Path(temporary)
        served = root / "served"
        served.mkdir()
        long_document(args.pack / "claims/CLM010", served / "long.pdf", 40)
        for row in list(claims.values())[:12]:
            target = served / "claims" / row["claim_id"]
            target.mkdir(parents=True)
            for name in row["files"]:
                source = args.pack / "claims" / row["claim_id"] / name
                (target / name).write_bytes(source.read_bytes())
        for port, handler in (
            (CORE, StandInCore),
            (FILES, partial(QuietFiles, directory=str(served))),
        ):
            server = ThreadingHTTPServer(("127.0.0.1", port), handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
        password = secrets.token_urlsafe(12)
        service = start_service(root / "state", password)
        try:
            # The same request ten times at once, then several claims together.
            with ThreadPoolExecutor(10) as pool:
                urls = set(pool.map(post, [request("CLM002")] * 10))
            check("Ten identical requests at once make one job", len(urls) == 1)
            names = ["CLM003", "CLM004", "CLM005", "CLM008"]
            start = monotonic()
            with ThreadPoolExecutor(4) as pool:
                queued = dict(zip(names, pool.map(post, map(request, names))))
            slowest = monotonic() - start
            check("Four claims accepted together", slowest < 5, f"{slowest:.2f} s")

            while client.get(queued["CLM003"]).json()["status"] == "queued":
                sleep(0.05)
            service.kill()  # power cut in the middle of a claim
            service.wait()
            service = start_service(root / "state", password)
            answers = {name: wait(url)[0] for name, url in queued.items()}
            expected = dict(CLM003=83767, CLM004=35700, CLM005=33733, CLM008=43743)
            amounts = {n: a["result"]["payable_amount"] for n, a in answers.items()}
            check("Every claim survives a crash", amounts == expected, str(amounts))

            body, seconds = wait(post(request("CLM010", ["long.pdf"])))
            answer = body["result"]
            correct = (answer["decision"], answer["payable_amount"]) == (
                "partial",
                44145,
            )
            detail = f"{seconds:.0f} s, {answer['decision']} {answer['payable_amount']}"
            check("Forty pages with repeated bills", correct, detail)

            links = request("CLM004")
            links["claim_id"], links["files"] = (
                "DEAD",
                links["files"] + [f"http://127.0.0.1:{FILES}/missing.pdf"],
            )
            body, _ = wait(post(links))
            decision = body["result"] and body["result"]["decision"]
            check("One dead link goes to an officer", decision == "query")

            # The officer desk, over HTTP, with the core losing the first receipt.
            check("Desk needs a login", client.get(BASE + "/").status_code == 401)
            desk = httpx.Client(
                base_url=BASE,
                auth=("officer", password),
                follow_redirects=True,
                trust_env=False,
                timeout=30,
            )
            folder = args.pack / "claims/CLM006"
            files = [("files", (f.name, f.read_bytes())) for f in folder.iterdir()]
            number = claims["CLM006"]["policy_number"]
            page = desk.post(
                "/upload",
                data=dict(claim="CLM006", policy=number, network="true"),
                files=files,
            )
            review = page.url.path
            for _ in range(300):
                if 'name="reason"' in (page := desk.get(review)).text:
                    break
                sleep(0.2)
            saved = desk.post(
                review + "/action",
                data=dict(decision="approve", amount=84400, reason="Checked the bill"),
            )
            check("Officer accepts the proposal", "Accepted" in saved.text)
            desk.post(review + "/sync")
            for _ in range(150):
                if "Reconciled" in (page := desk.get(review)).text:
                    break
                sleep(0.2)
            deliveries = StandInCore.deliveries
            check(
                "A lost receipt never records a second decision",
                "Reconciled" in page.text
                and len(deliveries) > 1
                and len(StandInCore.decisions) == 1,
                f"{len(deliveries)} deliveries, {len(StandInCore.decisions)} decision",
            )
        finally:
            service.kill()
            service.wait()
    raise SystemExit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
