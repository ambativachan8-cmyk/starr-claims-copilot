"""Load earlier claims so a new service recognises invoices that were already paid.

Run once after deployment, on the host that owns STARR_STATE. The running service does the
reading in the background and always serves live requests first.
"""

import argparse
import json
from pathlib import Path

from app.database import create_tables
from app.jobs import enqueue


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", type=Path, default=Path("../data"))
    pack = parser.parse_args().pack
    create_tables()
    claims = json.loads((pack / "claims_index.json").read_text())
    for claim in claims:
        folder = pack / "claims" / claim["claim_id"]
        documents = [(folder / name).read_bytes() for name in claim["files"]]
        enqueue(
            claim["claim_id"],
            claim["policy_number"],
            True,
            documents,
            channel="history",
        )
    print(len(claims), "earlier claims queued")


if __name__ == "__main__":
    main()
