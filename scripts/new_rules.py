"""Score the 2027 rules on claims worked out by hand: day care, hospitals outside the network,
both together, and the last day of the old rules.

It drives the real service through the test hook, with invented claims, invented policies and
a stand-in core, so the same file also scores an older build. No model, and nothing leaves
this computer.

python -m scripts.new_rules
"""

import json
import os
import tempfile
import threading
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from time import sleep

import httpx
import pymupdf

from scripts.compose_check import prepare, scan
from scripts.drill import BASE, CORE, FILES, QuietFiles, StandInCore, start_service

# Everyone is 61 in January 2027. SMART then pays 10% and SENIOR 20%. FAMILY never pays.
# claim: (what it tests, plan, network, admitted, discharged, treatment, bill lines,
#         (decision, payable, claim type))
WARD = "Room rent 2 4,000.00 8,000.00\nNursing charges 2,000.00\nPharmacy 10,000.00"
CLAIMS = {
    "LAST-DAY": (
        "admitted on 31 Dec 2026, so the old rules hold",
        *("SENIOR", False, "2026-12-31", "2027-01-02", "Diagnosis: Pneumonia", WARD),
        ("partial", 16000, "inpatient"),  # 20,000 less 20%
    ),
    "FIRST-DAY": (
        "the same claim one day later",
        *("SENIOR", False, "2027-01-01", "2027-01-03", "Diagnosis: Pneumonia", WARD),
        ("partial", 14000, "inpatient"),  # 20% + 15%, held to 30%
    ),
    "EXAMPLE": (
        "the client's own example, 50,000 becomes 35,000",
        *("SENIOR", False, "2027-01-04", "2027-01-07", "Diagnosis: Acute appendicitis"),
        "Room rent 3 4,000.00 12,000.00\nNursing charges 6,000.00\nSurgeon fees 20,000.00\n"
        "Pharmacy 12,000.00",
        ("partial", 35000, "inpatient"),
    ),
    "OUTSIDE": (
        "outside the network, no co-pay for age",
        *("FAMILY", False, "2027-01-05", "2027-01-07", "Diagnosis: Dengue fever", WARD),
        ("partial", 17000, "inpatient"),
    ),
    "OUTSIDE-61": (
        "outside the network, 10% for age and 15% on top",
        *("SMART", False, "2027-01-06", "2027-01-08", "Diagnosis: Typhoid fever", WARD),
        ("partial", 15000, "inpatient"),
    ),
    "INSIDE": (
        "a network hospital in 2027, nothing changes",
        *("FAMILY", True, "2027-01-07", "2027-01-09", "Diagnosis: Typhoid fever", WARD),
        ("approve", 20000, "inpatient"),
    ),
    "SHORT-YEAR": (
        "dates printed as 08/01/27",
        *("FAMILY", False, "08/01/27", "10/01/27", "Diagnosis: Dengue fever", WARD),
        ("partial", 17000, "inpatient"),
    ),
    "SAME-DATE": (
        "day care by its dates, with a bed above the room limit",
        *("FAMILY", True, "2027-01-08", "2027-01-08"),
        "Diagnosis: Chronic kidney disease\nProcedure: Haemodialysis",
        "Room rent 1 9,000.00 9,000.00\nNursing charges 1,500.00\nPharmacy 4,500.00",
        ("approve", 15000, "daycare"),
    ),
    "IN-WORDS": (
        "day care by the summary's words, discharged after midnight",
        *("FAMILY", True, "2027-01-11", "2027-01-12"),
        "Diagnosis: Chronic tonsillitis\nProcedure: Tonsillectomy, day care",
        "Room rent 1 10,000.00 10,000.00\nSurgeon fees 15,000.00\nPharmacy 5,000.00\n"
        "Gloves 200.00",
        ("approve", 30000, "daycare"),  # gloves are still not payable
    ),
    "CATARACT": (
        "day care, sub-limit, age and network together",
        *("SENIOR", False, "2027-01-12", "2027-01-12"),
        "Diagnosis: Cataract, right eye\nProcedure: Phacoemulsification, right eye",
        "Surgeon fees 25,000.00\nImplant lens 12,000.00\nPharmacy 8,000.00",
        ("partial", 21000, "daycare"),  # 45,000 held to 30,000, less 30%
    ),
    "CHEMO": (
        "day care outside the network, 25% in all",
        *("SMART", False, "2027-01-13", "2027-01-13"),
        "Diagnosis: Carcinoma of breast\nProcedure: Chemotherapy, day-care",
        "Room rent 1 8,000.00 8,000.00\nNursing charges 2,000.00\nPharmacy 10,000.00",
        ("partial", 15000, "daycare"),
    ),
    "WAITING": (
        "day care inside the 24-month wait",
        *("NEW", True, "2027-01-14", "2027-01-14"),
        "Diagnosis: Kidney stones\nProcedure: Lithotripsy",
        "Surgeon fees 22,000.00\nPharmacy 3,000.00",
        ("reject", 0, "daycare"),
    ),
    "UNLISTED": (
        "same date, but not a treatment the client listed. An officer decides",
        *("FAMILY", True, "2027-01-15", "2027-01-15", "Diagnosis: Dengue fever"),
        "Room rent 1 4,000.00 4,000.00\nNursing charges 1,000.00\nPharmacy 5,000.00",
        ("query", 10000, "daycare"),
    ),
    "OLD-SAME-DATE": (
        "same date in 2026 still goes to an officer",
        *("FAMILY", True, "2026-12-30", "2026-12-30"),
        "Diagnosis: Chronic kidney disease\nProcedure: Haemodialysis",
        "Room rent 1 4,000.00 4,000.00\nNursing charges 1,000.00\nPharmacy 5,000.00",
        ("query", 10000, "inpatient"),
    ),
}


def write_claim(served, number, claim):
    _, _, _, first, last, treatment, lines, _ = CLAIMS[claim]
    total = sum(float(line.split()[-1].replace(",", "")) for line in lines.splitlines())
    patient = "Example Hospital\n{}Name: Example Person\nAge: 61\n"
    summary = "DISCHARGE SUMMARY\n" + patient.format("") + treatment
    summary += f"\nDate of admission: {first}\nDate of discharge: {last}"
    bill = "FINAL BILL\n" + patient.format(f"Bill No: NR-{number}\n")
    bill += f"Admitted: {first}\nDischarged: {last}\nParticulars Amount\n"
    bill += f"{lines}\nTOTAL {total:,.2f}"
    with pymupdf.open() as document:
        for text in (summary, bill):
            page = document.new_page()
            page.insert_image(page.rect, stream=scan(text))
        document.save(served / f"{claim}.pdf")


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        root = Path(temporary)
        prepare(root)
        members = json.loads((root / "members.json").read_text())
        late = dict(PolicyNumber="NEW", FirstPolicyStartDate="2026-01-15")
        StandInCore.members = members | dict(NEW=members["FAMILY"] | late)
        for number, claim in enumerate(CLAIMS):
            write_claim(root / "served", 2041 + 137 * number, claim)
        files = partial(QuietFiles, directory=str(root / "served"))
        for port, handler in ((CORE, StandInCore), (FILES, files)):
            server = ThreadingHTTPServer(("127.0.0.1", port), handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
        os.environ |= dict(
            POLICY_DIR=str(root / "policies"), LLM_ENABLED="false", VISION_ENABLED="false"
        )
        desk = start_service(root / "state", password="")
        right = dict.fromkeys(("decision", "payable", "claim type", "all three"), 0)
        try:
            for claim, (meaning, plan, network, *_, wanted) in CLAIMS.items():
                body = dict(
                    claim_id=claim,
                    policy_number=plan,
                    files=[f"http://127.0.0.1:{FILES}/{claim}.pdf"],
                    network=network,
                )
                reply = httpx.post(BASE + "/api/eval/claims", json=body, trust_env=False)
                url = reply.raise_for_status().json()["status_url"]
                while (answer := httpx.get(url, trust_env=False).json())["status"] != "ready":
                    assert answer["status"] != "failed", claim
                    sleep(0.2)
                result = answer["result"]
                got = result["decision"], result["payable_amount"], result.get("claim_type")
                same = [a == b for a, b in zip(got, wanted)]
                for name, correct in zip(right, [*same, all(same)]):
                    right[name] += correct
                print("ok  " if all(same) else "MISS", f"{claim:14}", got, meaning, flush=True)
        finally:
            desk.terminate()
            desk.wait()
        print(" · ".join(f"{name} {count}/{len(CLAIMS)}" for name, count in right.items()))


if __name__ == "__main__":
    main()
