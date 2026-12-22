"""Start the real Compose stack from nothing and use it like the client would.

Invented claims, policies and members, and a stand-in core. Needs Docker and openssl.

python -m scripts.compose_check                      the production setup. No local model
python -m scripts.compose_check --models DIRECTORY   the on-prem setup with local.gguf
"""

import argparse
import json
import os
import secrets
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from time import monotonic, sleep

import httpx
import pymupdf

from scripts import pretend_cloud
from scripts.drill import CORE, FILES, QuietFiles, StandInCore

DESK = "http://127.0.0.1:8011"
COMPOSE = "docker compose -f compose.yaml -f scripts/compose.check.yaml".split()
# What docs/HOSTING.md puts in .env on the server, with an invented account number.
HOSTED = dict(
    READER_URL="https://bedrock-mantle.ap-south-1.api.aws",
    READER_MODEL="qwen.qwen3-vl-235b-a22b-instruct",
    READER_ROLE="arn:aws:iam::123456789012:role/starr-reader",
    READER_KEY="",
    VISION_ENABLED="true",
)
WORDING = """Invented Policy for Testing
2. Coverage
2.1 Room rent, nursing, medicines and tests during a hospital stay are covered.
3. Waiting periods
3.1 Illness that starts within 30 days of the first policy start date is not payable.
3.2 Cataract, hernia and knee replacement are payable only after 24 months of cover.
4. Limits
4.1 Room rent is payable up to {room} per day for a normal room and {icu} per day for ICU.
4.2 Above that limit, nursing and doctor fees are paid in the same proportion.
4.3 Cataract surgery is paid up to INR {cataract} per eye.
5. Exclusions
5.1 Gloves and toiletries are not payable.
5.2 Cosmetic treatment is excluded.
6. Cost sharing
6.1 {copay}
7. Claims
7.2 The company may ask for more documents.
7.4 Altered documents will be investigated."""
PLANS = {
    "SMART": dict(
        room="1% of the sum insured",
        icu="2% of the sum insured",
        cataract="40,000",
        copay="A co-payment of 10% applies when the insured is aged 61 or above.",
    ),
    "FAMILY": dict(
        room="INR 6,000",
        icu="INR 12,000",
        cataract="35,000",
        copay="No co-payment applies.",
    ),
    "SENIOR": dict(
        room="INR 5,000",
        icu="INR 10,000",
        cataract="30,000",
        copay="A co-payment of 20% applies to every claim.",
    ),
}
# claim: (plan, bill number, expenses, printed total, decision, payable, flags)
CLAIMS = {
    "ROOM": (
        "SMART",
        "T1",
        "Room rent 2 10,000.00 20,000.00\nNursing charges 4,000.00\nPharmacy 5,000.00\n"
        "Gloves 500.00",
        "29,500.00",
        ("partial", 15300, []),
    ),
    "CLEAN": (
        "FAMILY",
        "T2",
        "Room rent 2 4,000.00 8,000.00\nNursing charges 2,000.00\nPharmacy 6,000.00\n"
        "Gloves 200.00",
        "16,200.00",
        ("approve", 16000, []),
    ),
    "FORGED": (
        "SENIOR",
        "T3",
        "Pharmacy 3,000.00\nBlood test 1,000.00\nGloves 100.00",
        "14,100.00",
        ("query", 3200, ["total_mismatch"]),
    ),
    "UNKNOWN": (
        "FAMILY",
        "T4",
        "Pharmacy 3,000.00\nBlood test 1,000.00\nPhysiotherapy 900.00",
        "4,900.00",
        ("query", None, []),
    ),
    "LONG": (
        "SMART",
        "T5",
        "Room rent 2 10,000.00 20,000.00\nNursing charges 4,000.00\nPharmacy 5,000.00\n"
        "Gloves 500.00",
        "29,500.00",
        ("partial", 15300, []),
    ),
    "COPY": (
        "SMART",
        "T1",
        "Room rent 2 10,000.00 20,000.00\nNursing charges 4,000.00\nPharmacy 5,000.00\n"
        "Gloves 500.00",
        "29,500.00",
        ("query", 15300, ["duplicate_bill"]),
    ),
}
# One more clean claim for each trouble in hosted_checks.
CLAIMS |= {
    name: ("FAMILY", f"T{number}", *CLAIMS["CLEAN"][2:])
    for number, name in enumerate(("OUTAGE", "RECOVERED", "RENEWED", "REVOKED"), 6)
}


def scan(text):
    """A page as the desk receives it, an image with no text layer."""
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((60, 70), text, fontsize=16, lineheight=1.65)
        return page.get_pixmap(dpi=130, colorspace="gray").tobytes("jpeg")


def prepare(root):
    policies, served = root / "policies", root / "served"
    policies.mkdir()
    served.mkdir()
    members = {}
    for plan, limits in PLANS.items():
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((40, 60), WORDING.format(**limits), fontsize=9)
            document.save(policies / f"{plan.lower()}_policy_wording.pdf")
        members[plan] = dict(
            PolicyNumber=plan,
            Plan=plan,
            MemberName="Example Person",
            DateOfBirth="1965-06-15",
            FirstPolicyStartDate="2024-06-15",
            SumInsured="500000",
        )
    (root / "members.json").write_text(json.dumps(members))
    for claim, (_, number, lines, total, _) in CLAIMS.items():
        patient = "Example Hospital\n{}Name: Example Person\nAge: 61\n"
        summary = "DISCHARGE SUMMARY\n" + patient.format("")
        summary += "Diagnosis: Pneumonia\nDate of admission: 2026-06-15\n"
        summary += "Date of discharge: 2026-06-17"
        bill = "FINAL BILL\n" + patient.format(f"Bill No: {number}\n")
        bill += "Admitted: 2026-06-15\nDischarged: 2026-06-17\nParticulars Amount\n"
        bill += f"{lines}\nTOTAL {total}"
        images = [scan(summary), scan(bill)] * (20 if claim == "LONG" else 1)
        with pymupdf.open() as document:
            for image in images:
                page = document.new_page()
                page.insert_image(page.rect, stream=image)
            document.save(served / f"{claim}.pdf")
    for path in [root, *root.rglob("*")]:
        path.chmod(0o755 if path.is_dir() else 0o644)


def serve(root):
    """Runs inside the check container, on the desk's own loopback address."""
    StandInCore.members = json.loads((root / "members.json").read_text())
    core = ThreadingHTTPServer(("127.0.0.1", CORE), StandInCore)
    threading.Thread(target=core.serve_forever, daemon=True).start()
    if (root / "cloud.pem").exists():
        pretend_cloud.serve(root)
    handler = partial(QuietFiles, directory=str(root / "served"))
    ThreadingHTTPServer(("127.0.0.1", FILES), handler).serve_forever()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", type=Path)
    parser.add_argument("--serve", type=Path)
    options = parser.parse_args()
    if options.serve:
        return serve(options.serve)
    results = []

    def check(name, passed, detail=""):
        print("PASS" if passed else "FAIL", "·", name, "·", detail, flush=True)
        results.append(passed)

    root = Path(tempfile.mkdtemp())
    hosted = not options.models
    if hosted:
        COMPOSE.extend(["-f", "scripts/compose.hosted.yaml"])
        pretend_cloud.make_certificate(root)
    trouble = root / "trouble"
    trouble.write_text("none")
    prepare(root)
    profiles = "--profile public" if hosted else "--profile public --profile reader"
    password = secrets.token_urlsafe(12)
    settings = os.environ | dict(
        CHECK_DIR=str(root),
        POLICY_DIR=str(root / "policies"),
        MODEL_DIR=str((options.models or root / "no-models").resolve()),
        SOAP_USER="check",
        SOAP_PASSWORD="check",
        OFFICER_PASSWORD=secrets.token_urlsafe(12),
        OFFICERS=f"asha:{password}",
        EVAL_HOOK_ENABLED="true",
        LLM_ENABLED="true",
        SOAP_WRITES="true",
        SITE_DOMAIN="localhost",
        **(HOSTED if hosted else {}),
    )

    def compose(command, **options):
        return subprocess.run(
            [*COMPOSE, *command.split()], env=settings, text=True, **options
        )

    def running():
        for _ in range(120):
            try:
                return httpx.get(DESK + "/health").status_code == 200
            except httpx.HTTPError:
                sleep(0.5)

    client = httpx.Client(timeout=30)

    def post(claim):
        payload = dict(
            claim_id=claim,
            policy_number=CLAIMS[claim][0],
            files=[f"http://127.0.0.1:{FILES}/{claim}.pdf"],
            network=True,
        )
        reply = client.post(DESK + "/api/eval/claims", json=payload)
        return reply.raise_for_status().json()["status_url"]

    def finish(claim, url):
        for _ in range(1200):
            body = client.get(url).json()
            if body["status"] in ("ready", "failed"):
                break
            sleep(0.25)
        answer, wanted = body.get("result") or {}, CLAIMS[claim][-1]
        found = answer.get("decision"), answer.get("payable_amount")
        correct = found[0] == wanted[0] and answer.get("fraud_flags") == wanted[2]
        correct = correct and (wanted[1] is None or found[1] == wanted[1])
        check(f"{claim} claim", correct, f"{found} {answer.get('fraud_flags')}")

    def hosted_checks():
        """Lose the model and the borrowed role while the desk runs, and get both back."""
        names = compose("ps --all --services", capture_output=True).stdout.split()
        check("No local model was started", "reader" not in names, " ".join(names))

        copy = desk.get("/review/" + post("COPY").rsplit("/", 1)[1]).text
        seen = "read again by the vision model" in copy
        check("Doubtful pages sent to the hosted model as images", seen)

        def model_answers(claim, state):
            """Send a claim. The amount must hold, whether or not the model answers."""
            trouble.write_text(state)
            url = post(claim)
            finish(claim, url)
            text = desk.get("/review/" + url.rsplit("/", 1)[1]).text
            return "Clause reader unavailable" not in text

        check("Model down, rules carry on", not model_answers("OUTAGE", "down"))
        check("Model back without a restart", model_answers("RECOVERED", "none"))
        sleep(11)
        check("Working when the role is due for renewal", model_answers("RENEWED", "none"))
        check("Working after AWS ended the loan", model_answers("REVOKED", "revoked"))
        logs = compose("logs standin", capture_output=True).stdout
        loans = logs.count("Lent the role, session none")
        check("The role was renewed early", loans > 1, f"{loans} loans")

    try:
        start = monotonic()
        up = f"{profiles} up --build --wait --wait-timeout 600 -d"
        started = compose(up).returncode == 0
        check(
            "Clean start, every service healthy",
            started,
            f"{monotonic() - start:.0f} s",
        )
        if not started:
            raise SystemExit(1)
        read = compose(
            "exec -T desk python -m scripts.check_reader", capture_output=True
        )
        print(read.stdout + read.stderr[-800:])
        check("Model reads every policy limit", read.returncode == 0)
        secure = httpx.get("https://localhost/health", verify=False)
        check("HTTPS front door", secure.status_code == 200)
        check("Desk refuses strangers", client.get(DESK + "/").status_code == 401)

        first = ["ROOM", "CLEAN", "FORGED", "UNKNOWN", "LONG"]
        with ThreadPoolExecutor(5) as pool:
            urls = dict(zip(first, pool.map(post, first)))
        while client.get(urls["LONG"]).json()["status"] == "queued":
            sleep(0.1)
        compose("kill -s SIGKILL desk")
        compose(f"{profiles} up -d desk")
        compose("up -d --force-recreate --no-deps standin")
        check("Back after a hard kill", running())
        for claim, url in urls.items():
            finish(claim, url)
        if hosted:
            sleep(30)  # After the kill AWS was away, and the desk pauses before asking again.
        finish("COPY", post("COPY"))

        desk = httpx.Client(
            base_url=DESK, auth=("asha", password), follow_redirects=True, timeout=30
        )
        pdf = (root / "served/CLEAN.pdf").read_bytes()
        page = desk.post(
            "/upload",
            data=dict(claim="OFFICER", policy="FAMILY", network="true"),
            files=[("files", ("scan.pdf", pdf))],
        )
        review = page.url.path
        for _ in range(240):
            if 'name="reason"' in (page := desk.get(review)).text:
                break
            sleep(0.5)
        model_ran = "6 of 6 policy limits read by the model" in page.text
        check("Officer sees what the model read", model_ran)
        action = dict(decision="approve", amount=16000, reason="Checked the bill")
        desk.post(review + "/action", data=action)
        desk.post(review + "/sync")
        for _ in range(120):
            if "Reconciled" in (page := desk.get(review)).text:
                break
            sleep(0.5)
        check("Officer decision reaches the core", "Reconciled" in page.text)
        if hosted:
            hosted_checks()
        compose("ps --format table")
        stats = "docker stats --no-stream --format".split()
        subprocess.run([*stats, "{{.Name}} {{.MemUsage}} {{.CPUPerc}}"])
    finally:
        if not all(results):
            compose(f"{profiles} logs --tail 40")
        compose(f"{profiles} down -v --timeout 5")
    raise SystemExit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
