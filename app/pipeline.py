"""Same path for local uploads, hidden URL jobs and the offline evaluator."""

import hashlib
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter

import cv2

from app import config
from app.extract import combine, read_document
from app.pages import render
from app.rules import adjudicate, wording
from app.files import MAX_BATCH, MAX_FILE
from app.clauses import interpret


READERS = min(4, os.cpu_count() or 1)


def timed(work):
    start = perf_counter()
    return work(), perf_counter() - start


def read_safely(page):
    """One page that breaks the reader must not cost the officer the whole claim."""
    index, gray = page
    try:
        return *read_document(gray, index), True
    except (OSError, ValueError, cv2.error, subprocess.SubprocessError):
        blank = dict(kind="other", page=index, rows=[], observations={}, lines=[])
        return blank | dict(issues=[]), cv2.imencode(".jpg", gray)[1].tobytes(), False


def analyze(blobs, lookup, prior, save_image, progress=lambda label: None):
    times = {}
    start = perf_counter()
    unreadable = []
    pages = []
    size = 0
    for file_index, data in enumerate(blobs, 1):
        size += len(data)
        if size > MAX_BATCH or len(data) > MAX_FILE:
            raise ValueError("File size")
        try:
            pages += [(file_index, n, gray) for n, gray in enumerate(render(data), 1)]
        except Exception:
            # One corrupt scan must not hide the readable pages. An officer checks it.
            unreadable.append(f"File {file_index} could not be read")
        if len(pages) > 50:
            raise ValueError("Page limit")
    if not pages:
        raise ValueError("No readable page")
    docs = []
    # Tesseract runs as a separate process per page, so threads give real parallelism.
    # The slow core lookup shares the wait instead of adding to it.
    with ThreadPoolExecutor(READERS + 1) as pool:
        membership = pool.submit(timed, lookup)
        reads = pool.map(read_safely, enumerate(page[2] for page in pages))
        for (file_index, number, _), (doc, jpeg, readable) in zip(pages, reads):
            if not readable:
                unreadable.append(f"File {file_index}, page {number} could not be read")
            progress(f"Read page {len(docs) + 1} of {len(pages)}")
            save_image(len(docs), jpeg)
            digest = hashlib.sha256(jpeg).hexdigest()
            doc.update(file=file_index, number=number, digest=digest)
            docs.append(doc)
        if not any(doc["rows"] for doc in docs):
            raise ValueError("No readable page")
        times["ingest"] = perf_counter() - start
        progress("Checking membership")
        member, times["policy"] = membership.result()
    start = perf_counter()
    bundle = combine(docs, member, prior)
    bundle["issues"] += unreadable
    try:
        policy = wording(config.POLICIES, member["Plan"]) if member else None
    except (OSError, ValueError):
        policy = None
    progress("Reading policy clauses")
    reading, times["llm"] = timed(lambda: interpret(bundle, policy))
    result, trace = adjudicate(bundle, member, policy, reading)
    times["rules"] = perf_counter() - start - times["llm"]
    trace.update(docs=docs, times=times)
    return result, trace, bundle["bill_keys"]
