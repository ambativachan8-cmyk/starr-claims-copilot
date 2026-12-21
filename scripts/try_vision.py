"""Inspect a document locally. The early Gemini experiment was retired for residency."""

import sys
from pathlib import Path
from app.pages import render
from app.extract import read_document

if __name__ == "__main__":
    for path in sorted(Path(sys.argv[1]).iterdir()):
        for n, gray in enumerate(render(path.read_bytes())):
            doc, _ = read_document(gray, n)
            print(
                path.name,
                n + 1,
                doc["kind"],
                list(doc["observations"]),
                len(doc["lines"]),
                doc["issues"],
            )
