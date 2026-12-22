"""One process and one durable queue. Restart reclaims incomplete jobs."""

import logging
import threading
from decimal import Decimal
from time import perf_counter, sleep
import httpx
from sqlalchemy import select
from app import config
from app.core import Core, CoreFault
from app.database import SessionFactory
from app.files import download
from app.jobs import log
from app.models import EvalJob
from app.pipeline import analyze
from app.rules import rupees

core = Core()
logger = logging.getLogger("worker")


def recover():
    with SessionFactory.begin() as session:
        for job in session.scalars(
            select(EvalJob).where(EvalJob.status == "processing")
        ):
            # A claim that keeps bringing the service down must not block the others.
            stuck = job.attempts >= config.MAX_JOB_ATTEMPTS
            job.status = "failed" if stuck else "queued"
            job.progress = "Check documents" if stuck else "Queued"
            log(
                session,
                job,
                "Stopped after repeated interruptions"
                if stuck
                else "Recovered interrupted analysis",
            )


def claim_next_job():
    with SessionFactory.begin() as session:
        job = session.scalar(
            select(EvalJob)
            .where(EvalJob.status == "queued")
            # Live requests go ahead of desk practice and history backfill, and a new
            # claim never waits behind one that is being tried again.
            .order_by(EvalJob.channel != "eval", EvalJob.attempts, EvalJob.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if job:
            job.status = "processing"
            job.attempts += 1
            log(session, job, f"Started attempt {job.attempts}")
        return job


def process_job(job):
    folder = config.STATE / job.id
    folder.mkdir(exist_ok=True)
    download_seconds = 0

    def progress(label):
        with SessionFactory.begin() as session:
            session.get(EvalJob, job.id).progress = label

    def blobs():
        nonlocal download_seconds
        if job.channel != "eval":
            for file in sorted(folder.glob("input-*")):
                yield file.read_bytes()
        else:
            for n, url in enumerate(job.file_urls, 1):
                progress(f"Downloading {n} of {len(job.file_urls)}")
                start = perf_counter()
                try:
                    data = download(url)
                except (httpx.HTTPError, OSError, ValueError) as error:
                    rejected = isinstance(error, ValueError)
                    if not rejected and job.attempts < config.MAX_JOB_ATTEMPTS:
                        raise
                    # Report the missing file to an officer beside the pages we do have.
                    data = b""
                download_seconds += perf_counter() - start
                yield data

    def lookup():
        try:
            return core.policy(job.policy_number)
        except (CoreFault, httpx.HTTPError) as error:
            permanent = str(error) in (
                "NOT_CONFIGURED",
                "POLICY_NOT_FOUND",
                "INVALID_REQUEST",
                "POLICY_MISMATCH",
            )
            if not permanent and job.attempts < config.MAX_JOB_ATTEMPTS:
                raise
            return None

    def save_image(index, data):
        (folder / f"{index}.jpg").write_bytes(data)

    with SessionFactory() as session:
        # The first claim to present an invoice owns it, so resubmitting that claim is
        # never a duplicate. Officer practice uploads stay out of graded runs.
        owners = {}
        for claim_id, keys in session.execute(
            select(EvalJob.claim_id, EvalJob.bills)
            .where(
                EvalJob.channel.in_([job.channel, "history"]),
                EvalJob.status == "ready",
            )
            .order_by(EvalJob.channel != "history", EvalJob.created_at)
        ):
            for key in keys:
                owners.setdefault(key, claim_id)
        prior = {key: owner for key, owner in owners.items() if owner != job.claim_id}
    result, trace, bills = analyze(blobs(), lookup, prior, save_image, progress)
    trace["times"]["download"] = download_seconds
    trace["times"]["ingest"] -= download_seconds
    with SessionFactory.begin() as session:
        current = session.get(EvalJob, job.id)
        current.status = "ready"
        current.progress = "Ready"
        current.result = result
        current.trace = trace
        current.bills = bills
        current.error_message = None
        current.file_urls = []
        log(
            session,
            current,
            f"Proposed {result['decision']} · {rupees(result['payable_amount'])} · {len(trace['lines'])} lines · {trace['interpretation']['state']}",
        )


def run_one_job():
    job = claim_next_job()
    if not job:
        return False
    sleep(config.RETRY_WAIT_SECONDS * (job.attempts - 1))
    try:
        process_job(job)
    except Exception as error:
        with SessionFactory.begin() as session:
            current = session.get(EvalJob, job.id)
            retry = job.attempts < config.MAX_JOB_ATTEMPTS and not isinstance(
                error, ValueError
            )
            current.status = "queued" if retry else "failed"
            current.progress = "Retry pending" if retry else "Check documents"
            current.error_message = type(error).__name__
            if not retry:
                current.file_urls = []
            log(session, current, current.progress + " · " + current.error_message)
    return True


def reconcile_one():
    if not config.SOAP_WRITES:
        return False
    with SessionFactory() as session:
        job = session.scalar(
            select(EvalJob)
            .where(EvalJob.sync == "Pending", EvalJob.channel != "eval")
            .limit(1)
        )
    if job is None:
        return False
    receipt = dict(job.receipt or {})
    try:
        if "submission" not in receipt:
            receipt["submission"] = core.push(job.claim_id, job.action)
        receipt["status"] = core.status(job.claim_id)
        status = receipt["status"]
        verified = (
            status.get("Status") == "DECIDED"
            and status["ReferenceNumber"] == receipt["submission"]["ReferenceNumber"]
            and Decimal(status["PayableAmount"]) == Decimal(str(job.action["amount"]))
        )
        outcome = "Reconciled" if verified else "Check status"
    except Exception as error:
        outcome = "Check status"
        receipt["error"] = type(error).__name__
    with SessionFactory.begin() as session:
        current = session.get(EvalJob, job.id)
        current.receipt = receipt
        current.sync = outcome
        log(session, current, "Core · " + outcome)
    return True


def worker_loop(stop_event):
    while not stop_event.is_set():
        try:
            processed = run_one_job()
            synced = reconcile_one()
            if not (processed or synced):
                stop_event.wait(config.WORKER_POLL_SECONDS)
        except Exception as error:
            logger.error("Worker recovered from %s", type(error).__name__)
            stop_event.wait(1)


def start_worker_thread():
    recover()
    stop_event = threading.Event()
    thread = threading.Thread(
        target=worker_loop, args=(stop_event,), daemon=True, name="worker"
    )
    thread.start()

    def stop():
        stop_event.set()
        thread.join(timeout=5)

    return stop
