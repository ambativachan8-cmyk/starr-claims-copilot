"""Transactional intake and audit records shared by API and desk."""

import hashlib
import json
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from app.database import SessionFactory
from app.models import Event, EvalJob, new_job_id
from app import config


def log(session, job, message, actor="system"):
    session.add(Event(job=job.id, message=message, actor=actor))


def enqueue(claim_id, policy_number, network, files, upload=False):
    channel = "desk" if upload else "eval"
    references = (
        [hashlib.sha256(data).hexdigest() for data in files] if upload else files
    )
    fingerprint = hashlib.sha256(
        json.dumps([channel, claim_id, policy_number, network, references]).encode()
    ).hexdigest()
    with SessionFactory() as session:
        query = select(EvalJob).where(EvalJob.fingerprint == fingerprint)
        previous = session.scalar(query)
        if previous:
            return previous.id
        job = EvalJob(
            id=new_job_id(),
            claim_id=claim_id,
            policy_number=policy_number,
            network=network,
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
