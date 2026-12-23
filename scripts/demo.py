"""Try the desk in one command. Needs only Python and Tesseract, no login and no claims pack.

Five invented claims, invented policies and a stand-in core. Nothing leaves this computer.

python -m scripts.demo     then open http://127.0.0.1:8030/ and stop it with Ctrl+C
"""

import json
import os
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import httpx

from scripts.compose_check import CLAIMS, prepare
from scripts.drill import BASE, CORE, StandInCore, start_service

SHOWN = {
    "ROOM": "room above the plan limit, and a co-pay",
    "CLEAN": "nothing wrong",
    "FORGED": "the total is not the sum of its rows",
    "UNKNOWN": "an expense that no rule knows",
    "COPY": "the invoice of the first claim again",
}


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        root = Path(temporary)
        prepare(root)
        StandInCore.members = json.loads((root / "members.json").read_text())
        core = ThreadingHTTPServer(("127.0.0.1", CORE), StandInCore)
        threading.Thread(target=core.serve_forever, daemon=True).start()
        os.environ["POLICY_DIR"] = str(root / "policies")
        # The demo shows the rules alone, whatever model this computer is set up for.
        os.environ |= dict(LLM_ENABLED="false", VISION_ENABLED="false")
        desk = start_service(root / "state", password="")
        try:
            for claim, meaning in SHOWN.items():
                form = dict(claim=claim, policy=CLAIMS[claim][0], network="true")
                pages = (root / "served" / f"{claim}.pdf").read_bytes()
                files = [("files", (f"{claim}.pdf", pages, "application/pdf"))]
                reply = httpx.post(BASE + "/upload", data=form, files=files, trust_env=False)
                assert reply.status_code == 303, reply.text
                print(f"{claim:8} {meaning}")
            print(f"Open {BASE}/ and press Ctrl+C here to stop")
            desk.wait()
        except KeyboardInterrupt:
            pass
        finally:
            desk.terminate()
            desk.wait()


if __name__ == "__main__":
    main()
