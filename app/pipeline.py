"""Same path for local uploads, hidden URL jobs and the offline evaluator."""

import copy
import hashlib
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from time import perf_counter

import cv2

from app import config, vision
from app.clauses import SPENT, cost_inr, interpret
from app.combine import combine, drop_summary
from app.files import MAX_BATCH, MAX_FILE
from app.pages import render
from app.policy import wording
from app.readings import read_document
from app.rules import adjudicate

READERS = min(4, os.cpu_count() or 1)


def timed(work):
    start = perf_counter()
    return work(), perf_counter() - start


def read_safely(page):
    """One page that breaks the reader must not cost the officer the whole claim."""
    index, gray = page
    try:
        doc, jpeg = read_document(gray, index)
        return doc, jpeg, not doc.pop("unread", False)
    except (OSError, ValueError, cv2.error, subprocess.SubprocessError):
        blank = dict(kind="other", page=index, rows=[], observations={}, lines=[])
        return blank | dict(issues=[]), cv2.imencode(".jpg", gray)[1].tobytes(), False


def usable(member):
    """The member record, or None when the core left out something the rules need."""
    try:
        date.fromisoformat(member["DateOfBirth"])
        date.fromisoformat(member["FirstPolicyStartDate"])
        int(member["SumInsured"])
        complete = member["MemberName"] and member["PolicyNumber"] and member["Plan"]
    except (KeyError, TypeError, ValueError):
        return None
    return member if complete else None


def analyze(
    blobs,
    lookup,
    prior,
    save_image,
    progress=lambda label: None,
    in_network=lambda hospital: True,
):
    SPENT.clear()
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
    docs, images = [], []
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
            images.append(jpeg)
            digest = hashlib.sha256(jpeg).hexdigest()
            doc.update(file=file_index, number=number, digest=digest)
            docs.append(doc)
        if not any(doc["rows"] for doc in docs):
            raise ValueError("No readable page")
        times["ingest"] = perf_counter() - start
        progress("Checking membership")
        member, times["policy"] = membership.result()
        member = usable(member)
    start = perf_counter()
    drop_summary(docs)
    first = copy.deepcopy(docs)
    bundle = combine(docs, member, prior)
    times["vision"] = 0
    if config.VISION_ENABLED and (bundle["issues"] or bundle["flags"]):
        # Before asking an officer or accusing anyone, read the pages a second way.
        progress("Reading the pages again")
        copies = {doc["page"] for doc in docs if "copy_of" in doc}
        unique = [doc for doc in first if doc["page"] not in copies]
        again, times["vision"] = timed(lambda: vision.read_again(unique, images))
        if again:
            docs, before = first, bundle["flags"]
            bundle = combine(docs, member, prior)
            bundle["notes"].append(
                f"{again} page(s) were read again by the vision model"
            )
            for flag in set(before) - set(bundle["flags"]):
                bundle["notes"].append(
                    "Second reading cleared: " + flag.replace("_", " ")
                )
        else:
            bundle["notes"].append("The vision model gave no second reading of the pages")
    bundle["issues"] += unreadable
    try:
        policy = wording(config.POLICIES, member["Plan"]) if member else None
    except (OSError, ValueError):
        policy = None
    progress("Reading policy clauses")
    reading, times["llm"] = timed(lambda: interpret(bundle, policy))
    known = in_network(bundle["hospital"])
    result, trace = adjudicate(bundle, member, policy, reading, known)
    times["rules"] = perf_counter() - start - times["llm"] - times["vision"]
    for doc in docs:
        doc.pop("elsewhere", None)  # Only the second reading needs it.
    trace.update(docs=docs, times=times, model_inr=cost_inr())
    return result, trace, bundle["bill_keys"]
