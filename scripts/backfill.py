"""Load earlier claims so a new service recognises invoices that were already paid.

Run once after deployment, on the host that owns STARR_STATE. The running service does the
reading in the background and always serves live requests first.

--channel desk loads them as practice claims instead. Officers can review them, and an API
claim that sends the same invoice under a new claim ID is then not called a duplicate.

--channel trial fills the evaluator's desk, which nobody else sees. --only picks a few claims:
docker compose --profile history run --rm history python -m scripts.backfill --pack /pack \
    --channel trial --only CLM001 CLM002 CLM008
"""

import argparse
import json
from pathlib import Path

from app.database import create_tables
from app.jobs import enqueue


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", type=Path, default=Path("../data"))
    parser.add_argument("--channel", choices=("history", "desk", "trial"), default="history")
    parser.add_argument("--only", nargs="+", metavar="CLAIM_ID")
    arguments = parser.parse_args()
    pack = arguments.pack
    create_tables()
    claims = json.loads((pack / "claims_index.json").read_text())
    if arguments.only:
        claims = [claim for claim in claims if claim["claim_id"] in arguments.only]
    for claim in claims:
        folder = pack / "claims" / claim["claim_id"]
        documents = [(folder / name).read_bytes() for name in claim["files"]]
        enqueue(
            claim["claim_id"],
            claim["policy_number"],
            True,
            documents,
            channel=arguments.channel,
        )
    print(len(claims), "earlier claims queued")


if __name__ == "__main__":
    main()
