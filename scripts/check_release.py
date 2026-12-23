"""Lightweight tracked-file and history checks. Review diffs as well."""

import re
import subprocess
from pathlib import Path


def git(*args):
    return subprocess.check_output(["git", *args])


# A screenshot of an invented claim from scripts.demo, and a chart of the ten Hindi digits.
OUR_PICTURES = ("docs/review.jpg", "app/hindi_digits.png")


def main():
    blocked = re.compile(
        r"(^|/)(\.env(?!\.example$)|data/|_context/|\.venv/)|\.(db|jpe?g|png|pdf|zip|gguf|sqlite|log)$",
        re.I,
    )
    secrets = re.compile(
        rb"(?i)github_pat_[\w]{18}|gh[pousr]_\w{20}|sk-[\w-]{20}|AIza[\w-]{32}|-----BEGIN \w+ PRIVATE KEY|(?:soap_password|officer_password|evaluator_password)[ \t]*=[ \t]*['\"]?(?!password\b)[a-z0-9_-]{8,}"
    )
    violations = []
    checked = set()
    for revision in git("rev-list", "--all").decode().splitlines() + [None]:
        listing = git("ls-tree", "-r", revision) if revision else git("ls-files", "-s")
        for record in listing.decode().splitlines():
            metadata, path = record.split("\t", 1)
            blob = metadata.split()[2 if revision else 1]
            if blocked.search(path) and path not in OUR_PICTURES:
                violations.append(("private file", path))
            if blob in checked:
                continue
            checked.add(blob)
            if secrets.search(git("cat-file", "blob", blob)):
                violations.append(("possible credential", path))
    for path in Path("app").rglob("*.py"):
        if re.search(
            r"gold_set|claims_index|CLM\d{3}", path.read_text(encoding="utf8")
        ):
            violations.append(("runtime fixture dependency", str(path)))
    if violations:
        raise SystemExit(str(violations))
    print(
        len(checked),
        "distinct Git blobs checked. No matching private paths, token patterns or runtime fixture references.",
    )


if __name__ == "__main__":
    main()
