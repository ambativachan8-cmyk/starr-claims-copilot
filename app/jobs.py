"""Transactional intake and audit records shared by API and desk."""

import hashlib
import json
from pathlib import Path
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from app.database import SessionFactory
from app.models import Event, EvalJob, new_job_id
from app import config

ENGINE = hashlib.sha256(
    b"".join(f.read_bytes() for f in sorted(Path(__file__).parent.glob("*.py")))
).hexdigest()[:12]


def policy_version():
    """Changes with any policy PDF, so a claim sent again is judged by the new wording."""
    pdfs = sorted(Path(config.POLICIES).glob("*.pdf"))
    return hashlib.sha256(b"".join(pdf.read_bytes() for pdf in pdfs)).hexdigest()[:12]


def log(session, job, message, actor="system"):
    session.add(Event(job=job.id, message=message, actor=actor))


def enqueue(claim_id, policy_number, network, files, channel="eval"):
    """The same request reuses one job. New code, a new policy wording, a failure or an
    answer given while the core was unavailable runs again."""
    upload = channel != "eval"
    if channel == "trial":
        # The core knows a claim by its ID, so a trial must never carry a real one.
        claim_id = ("TRIAL-" + claim_id.removeprefix("TRIAL-"))[:64]
    references = (
        [hashlib.sha256(data).hexdigest() for data in files] if upload else files
    )
    request = [channel, claim_id, policy_number, network, references]
    fingerprint = hashlib.sha256(
        json.dumps([ENGINE, policy_version(), *request]).encode()
    ).hexdigest()
    with SessionFactory() as session:
        query = select(EvalJob).where(EvalJob.fingerprint == fingerprint)
        previous = session.scalar(query)
        if previous:
            failed = previous.status == "failed"
            outage = previous.status == "ready" and (previous.trace or {}).get(
                "core_unavailable"
            )
            if failed or outage:
                # The old answer goes now, so nobody reads it as the new one. The bills
                # stay, so this claim still owns its invoice while it runs again.
                again = dict(
                    status="queued",
                    attempts=0,
                    progress="Queued",
                    file_urls=[] if upload else files,
                    result=None,
                    trace=None,
                    error_message=None,
                )
                # Checked again as it is written: an officer may just have decided, or a
                # second identical request may already have restarted it.
                changed = session.execute(
                    update(EvalJob)
                    .where(
                        EvalJob.id == previous.id,
                        EvalJob.status == previous.status,
                        EvalJob.action.is_(None),
                    )
                    .values(again)
                )
                if changed.rowcount:
                    reason = "failure" if failed else "the core was unavailable"
                    log(session, previous, "Resubmitted after " + reason)
                session.commit()
            return previous.id
        job = EvalJob(
            id=new_job_id(),
            claim_id=claim_id,
            policy_number=policy_number,
            network=network is not False,
            network_known=network is not None,
            fingerprint=fingerprint,
            file_urls=[] if upload else files,
            channel=channel,
        )
        session.add(job)
        try:
            session.flush()
            if upload:
                folder = config.STATE / job.id
                folder.mkdir()
                for n, data in enumerate(files):
                    (folder / f"input-{n:02d}").write_bytes(data)
            log(session, job, f"Received {len(files)} file(s) via {channel}")
            session.commit()
        except IntegrityError:
            session.rollback()
            existing = session.scalar(query)
            if not existing:
                raise
            return existing.id
        return job.id
