"""Same path for local uploads, hidden URL jobs and the offline evaluator."""

import hashlib
from time import perf_counter

from app import config
from app.extract import combine, read_document
from app.pages import render
from app.rules import adjudicate, wording
from app.files import MAX_BATCH, MAX_FILE
from app.clauses import interpret


def analyze(blobs, lookup, prior, save_image, progress=lambda label: None):
    times = {}
    start = perf_counter()
    docs = []
    size = 0
    for file_index, data in enumerate(blobs, 1):
        size += len(data)
        if not data or size > MAX_BATCH or len(data) > MAX_FILE:
            raise ValueError("File size")
        for page_num, gray in enumerate(render(data), 1):
            if len(docs) >= 50:
                raise ValueError("Page limit")
            progress(f"Reading page {len(docs) + 1} · file {file_index}")
            doc, jpeg = read_document(gray, len(docs))
            save_image(len(docs), jpeg)
            doc.update(
                file=file_index,
                number=page_num,
                digest=hashlib.sha256(jpeg).hexdigest(),
            )
            docs.append(doc)
    times["ingest"] = perf_counter() - start
    progress("Checking membership")
    start = perf_counter()
    member = lookup()
    times["policy"] = perf_counter() - start
    start = perf_counter()
    bundle = combine(docs, member, prior)
    try:
        policy = wording(config.POLICIES, member["Plan"]) if member else None
    except (OSError, ValueError):
        policy = None
    result, trace = adjudicate(bundle, member, policy)
    times["rules"] = perf_counter() - start
    progress("Verifying clause interpretation")
    start = perf_counter()
    trace["interpretation"] = interpret(trace)
    times["llm"] = perf_counter() - start
    trace.update(docs=docs, times=times)
    return result, trace, bundle["bill_keys"]
