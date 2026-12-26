"""One process and one durable queue. Restart reclaims incomplete jobs."""

import faulthandler
import logging
import sys
import threading
from decimal import Decimal
from time import perf_counter, sleep
from xml.etree.ElementTree import ParseError

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.orm import aliased

from app import config
from app.combine import STAY_KEY, lookalike, same_stay
from app.core import Core, CoreFault
from app.database import SessionFactory
from app.extract import normalize
from app.files import download
from app.jobs import log
from app.models import EvalJob, Hospital
from app.pipeline import analyze
from app.rules import CLAIM_TYPES, RESOLVE, rupees

core = Core()
logger = logging.getLogger("worker")

# Once links that give nothing have cost a claim this long, the rest are left to an officer.
DEAD_LINK_SECONDS = 120

# A claim that shows no progress for this long never will. No page or download takes so long.
STUCK_SECONDS = 600

# Our own error texts, in words an officer can act on. Any other text may hold a link.
REASONS = {
    "No readable page": "No readable page",
    "Page limit": "More than 50 pages",
    "File size": "A file is over 12 MB or the claim is over 64 MB",
    "No file downloaded": "None of the files could be downloaded",
}


def reason(error):
    if isinstance(error, ValueError):
        return REASONS.get(str(error), "The documents could not be processed")
    return type(error).__name__


def restart_if_stuck():
    """There is one worker, so a claim that hangs would block every later one. Unless this is
    called again in time, the process ends, Docker starts it again and recover() decides."""
    faulthandler.dump_traceback_later(STUCK_SECONDS, exit=True, file=sys.__stderr__)


def recover():
    with SessionFactory.begin() as session:
        for job in session.scalars(
            select(EvalJob).where(EvalJob.status == "processing")
        ):
            # A claim that keeps bringing the service down must not block the others.
            stuck = job.attempts >= config.MAX_JOB_ATTEMPTS
            job.status = "failed" if stuck else "queued"
            job.progress = "Check documents" if stuck else "Queued"
            if stuck:
                job.error_message = "Stopped after repeated interruptions"
            log(
                session,
                job,
                job.error_message if stuck else "Recovered interrupted analysis",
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
        )
        if job is None:
            return None
        # Checked again as it is written, so only one of two workers can take it.
        taken = session.execute(
            update(EvalJob)
            .where(EvalJob.id == job.id, EvalJob.status == "queued")
            .values(status="processing", attempts=EvalJob.attempts + 1)
        )
        if not taken.rowcount:
            return None
        session.refresh(job)
        log(session, job, f"Started attempt {job.attempts}")
        return job


PAID = EvalJob.action["decision"].as_string().in_(("approve", "partial"))

# When a claim first came in. Signed links expire, so a claim that failed may come again with
# new ones, and it keeps its place. Papers we did read count from the day they came.
attempt = aliased(EvalJob)
RECEIVED = (
    select(func.min(attempt.created_at))
    .where(
        attempt.claim_id == EvalJob.claim_id,
        attempt.channel == EvalJob.channel,
        (attempt.id == EvalJob.id) | (attempt.status == "failed"),
    )
    .scalar_subquery()
)
APART = ("history", "trial")


def received(session, job):
    return session.scalar(select(RECEIVED).where(EvalJob.id == job.id))


def earlier_invoices(session, job):
    """Invoice numbers seen in other claims, with the claim that was received first. A claim
    sent again keeps its own invoices, and officers' practice uploads stay out of graded runs."""
    owners = {}
    received_earlier = (EvalJob.channel == "history") & (job.channel not in APART) | (
        (EvalJob.channel == job.channel)
        # An officer may already have paid a claim that was received after this one.
        & ((RECEIVED < received(session, job)) | PAID)
    )
    for claim_id, keys in session.execute(
        select(EvalJob.claim_id, EvalJob.bills)
        # Not only ready claims: one that runs again keeps the invoice it owns.
        .where(received_earlier)
        .order_by(EvalJob.channel != "history", RECEIVED)
    ):
        for key in keys:
            owners.setdefault(key, claim_id)
    return {key: owner for key, owner in owners.items() if owner != job.claim_id}


def flag_copies(session, job, invoices, paid=False):
    """Mark undecided claims that hold the same invoice. A later claim can finish first,
    before we knew this one's invoice. Once an officer pays this one, every other copy counts,
    whichever came first."""
    ours = {lookalike(key) for key in invoices}
    later = EvalJob.channel == job.channel
    if not paid:
        later &= RECEIVED > received(session, job)
    if job.channel == "history":
        later |= EvalJob.channel.not_in(APART)
    for copy in session.scalars(
        select(EvalJob).where(
            later,
            EvalJob.claim_id != job.claim_id,
            EvalJob.status == "ready",
            EvalJob.action.is_(None),
        )
    ):
        if shared := ours & {lookalike(key) for key in copy.bills}:
            reason = "an officer has paid" if paid else "was received first but read later"
            mark_copy(session, copy, job.claim_id, reason, shared)


def mark_copy(session, copy, owner, reason, shared):
    flags = copy.result["fraud_flags"]
    if "duplicate_bill" in flags:
        return
    why = f"{CLAIM_TYPES[copy.result.get('claim_type', 'inpatient')]}. {RESOLVE}"
    if all(key.startswith(lookalike(STAY_KEY)) for key in shared):
        # Another bill number may be a corrected bill, so this is a question and no accusation.
        question = same_stay(owner)
        if question not in copy.trace["issues"] and copy.result["decision"] != "reject":
            copy.result = copy.result | dict(decision="query")
            copy.trace = copy.trace | dict(issues=[*copy.trace["issues"], question], why=why)
            log(session, copy, question)
        return
    flags = sorted([*flags, "duplicate_bill"])
    copy.result = copy.result | dict(decision="query", fraud_flags=flags)
    note = f"Invoice already claimed under {owner}"
    copy.trace = copy.trace | dict(
        notes=[*copy.trace["notes"], note],
        needed=sorted({*copy.trace["needed"], "7.4"}),
        why=why,
    )
    log(session, copy, f"{note}, which {reason}")


def download_files(job, progress, notes):
    """Yield each file of an evaluation claim, or empty bytes for one we cannot get."""
    dead_hosts, wasted, received = set(), 0, False
    for n, url in enumerate(job.file_urls, 1):
        progress(f"Downloading {n} of {len(job.file_urls)}")
        start = perf_counter()
        host = url.split("/")[2]
        skip = host in dead_hosts or wasted > DEAD_LINK_SECONDS
        try:
            data = b"" if skip else download(url)
        except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError) as error:
            rejected = isinstance(error, (ValueError, httpx.InvalidURL))
            if not rejected and job.attempts < config.MAX_JOB_ATTEMPTS:
                raise
            # Report the missing file to an officer beside the pages we do have.
            data = b""
            wasted += perf_counter() - start
            # A host we cannot reach is not asked again in this attempt. One that
            # answers slowly or refuses a single file still gets its other files.
            if isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout, OSError)):
                dead_hosts.add(host)
        notes["download"] += perf_counter() - start
        received = received or bool(data)
        yield data
    if not received:
        raise ValueError("No file downloaded")


def find_policy(job, notes):
    """Ask the core for the policy. Return None when it has none or stays out of reach."""
    try:
        return core.policy(job.policy_number)
    except (CoreFault, httpx.HTTPError, ParseError) as error:
        permanent = str(error) in (
            "NOT_CONFIGURED",
            "POLICY_NOT_FOUND",
            "INVALID_REQUEST",
            "POLICY_MISMATCH",
        )
        if not permanent and job.attempts < config.MAX_JOB_ATTEMPTS:
            raise
        # Missing credentials are our fault, not the core's answer about this policy.
        notes["core_unavailable"] = not permanent or str(error) == "NOT_CONFIGURED"
        return None


def side(channel):
    return "trial" if channel == "trial" else "desk"


def hospital_key(name):
    return normalize(name)[:128]


def network_of(job, hospital):
    """True, False, or None when neither the claim nor an earlier officer's answer says."""
    if job.network_known:
        return job.network
    with SessionFactory() as session:
        known = hospital and session.get(Hospital, (side(job.channel), hospital_key(hospital)))
        return known.in_network if known else None


def process_job(job):
    folder = config.STATE / job.id
    folder.mkdir(exist_ok=True)
    notes = dict(download=0, core_unavailable=False)

    def progress(label):
        restart_if_stuck()
        with SessionFactory.begin() as session:
            session.get(EvalJob, job.id).progress = label

    if job.channel == "eval":
        files = download_files(job, progress, notes)
    else:
        files = (file.read_bytes() for file in sorted(folder.glob("input-*")))

    def save_image(index, data):
        (folder / f"{index}.jpg").write_bytes(data)

    with SessionFactory() as session:
        prior = earlier_invoices(session, job)
    result, trace, bills = analyze(
        files,
        lambda: find_policy(job, notes),
        prior,
        save_image,
        progress,
        in_network=lambda hospital: network_of(job, hospital),
    )
    trace["times"]["download"] = notes["download"]
    trace["times"]["ingest"] -= notes["download"]
    # An identical later request reads this to know that the answer deserves a new run.
    trace["core_unavailable"] = notes["core_unavailable"]
    # Anyone can post to the evaluation address. Papers of another person, or a policy the
    # core does not know, must not turn the real patient's later claim into a "copy".
    unknown_member = trace.get("member") is None and not notes["core_unavailable"]
    if unknown_member or "name_age_mismatch" in result["fraud_flags"]:
        trace["held_bills"], bills = bills, []  # They count once an officer pays the claim.
    with SessionFactory.begin() as session:
        current = session.get(EvalJob, job.id)
        if current.attempts != job.attempts:
            return  # A restarted service has taken this claim over. Its answer counts.
        current.status = "ready"
        current.progress = "Ready"
        current.result = result
        current.trace = trace
        current.bills = bills
        current.error_message = None
        current.file_urls = []
        session.flush()  # From here on nobody else can write until we have finished.
        flag_copies(session, current, set(bills) - set(prior))
        log(
            session,
            current,
            f"Proposed {result['decision']} · {rupees(result['payable_amount'])} · "
            f"{len(trace['lines'])} lines · {trace['interpretation']['state']}",
        )
        # An officer may have paid a copy while we were reading.
        for key, owner in earlier_invoices(session, current).items():
            if key not in prior and lookalike(key) in map(lookalike, bills):
                mark_copy(session, current, owner, "an officer has paid", {lookalike(key)})


def run_one_job():
    job = claim_next_job()
    if not job:
        return False
    sleep(config.RETRY_WAIT_SECONDS * (job.attempts - 1))
    restart_if_stuck()
    try:
        process_job(job)
    except Exception as error:
        with SessionFactory.begin() as session:
            current = session.get(EvalJob, job.id)
            if current.attempts != job.attempts:
                return True  # A restarted service has taken this claim over.
            retry = job.attempts < config.MAX_JOB_ATTEMPTS and not isinstance(
                error, ValueError
            )
            current.status = "queued" if retry else "failed"
            current.progress = "Retry pending" if retry else "Check documents"
            current.error_message = reason(error)
            if not retry:
                current.file_urls = []
            log(session, current, current.progress + " · " + current.error_message)
    finally:
        faulthandler.cancel_dump_traceback_later()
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
    restart_if_stuck()  # The core can hang as well.
    receipt = dict(job.receipt or {})
    receipt.pop("error", None)  # An earlier attempt's error is in the activity log.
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
    finally:
        faulthandler.cancel_dump_traceback_later()
    with SessionFactory.begin() as session:
        current = session.get(EvalJob, job.id)
        if current.sync != "Pending":
            return True  # A second process was faster. Its receipt stays.
        current.receipt = receipt
        current.sync = outcome
        reference = receipt.get("submission", {}).get("ReferenceNumber", "no reference")
        problem = " · " + receipt["error"] if "error" in receipt else ""
        log(session, current, f"Core · {outcome} · {reference}{problem}")
    return True


def worker_loop(stop_event):
    interrupted = False
    while not stop_event.is_set():
        try:
            if interrupted:
                # The disk may have been full when a claim's outcome was to be saved. This
                # is the only worker, so a claim still marked as processing is nobody's.
                recover()
                interrupted = False
            processed = run_one_job()
            synced = reconcile_one()
            if not (processed or synced):
                stop_event.wait(config.WORKER_POLL_SECONDS)
        except Exception as error:
            logger.error("Worker recovered from %s", type(error).__name__)
            interrupted = True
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
