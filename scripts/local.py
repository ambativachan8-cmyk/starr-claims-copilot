"""Loopback-only Windows demo using the supplied synthetic sandbox pack."""

import os
import re
from pathlib import Path
import uvicorn


def main():
    lab = Path(os.environ["LOCALAPPDATA"]) / "StarrLab"
    os.environ.update(
        STARR_STATE=str(lab.parent / "StarrReview"),
        PUBLIC_BASE_URL="",
        LOCAL_FIXTURES="http://127.0.0.1:8012",
        EVAL_HOOK_ENABLED="true",
        SOAP_WRITES="false",
        LLM_ENABLED="true",
    )
    if not os.environ.get("SOAP_PASSWORD"):
        notes = Path("../data/README.md").read_text(encoding="utf8")
        match = re.search(
            r"username \x60([^\x60]+)\x60, password \x60([^\x60]+)\x60", notes
        )
        if not match:
            raise SystemExit(
                "Set SOAP_USER and SOAP_PASSWORD for the synthetic sandbox."
            )
        os.environ["SOAP_USER"], os.environ["SOAP_PASSWORD"] = match.groups()
    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=8011,
        access_log=False,
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
