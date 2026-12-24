"""Database tables.

EvalJob is both the record of a test-hook claim and our job queue: the worker
picks rows with status 'queued'. Using the database as the queue means one less
moving part (no Redis or Celery) and the queue survives restarts.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Integer, String, Text, true
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_job_id() -> str:
    return uuid.uuid4().hex


class EvalJob(Base):
    __tablename__ = "eval_jobs"
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    progress: Mapped[str] = mapped_column(String(128), default="Queued")
    trace: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    bills: Mapped[list] = mapped_column(JSON, default=list)
    action: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    sync: Mapped[str] = mapped_column(String(32), default="Not sent")
    receipt: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    channel: Mapped[str] = mapped_column(String(16), default="eval")

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_job_id)
    claim_id: Mapped[str] = mapped_column(String(64), index=True)
    policy_number: Mapped[str] = mapped_column(String(64))
    file_urls: Mapped[list] = mapped_column(JSON)
    network: Mapped[bool] = mapped_column(Boolean, default=True)
    # False when the officer left it open. The hospital then decides, or an officer does.
    network_known: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())

    # queued -> processing -> ready | failed  (names fixed by the organisers)
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class Hospital(Base):
    """What an officer said about a hospital, so the next claim from it need not ask. The
    evaluator's answers stay on the evaluator's side."""

    __tablename__ = "hospitals"
    side: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    in_network: Mapped[bool] = mapped_column(Boolean)


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    job: Mapped[str] = mapped_column(String(32), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    actor: Mapped[str] = mapped_column(String(32))
    message: Mapped[str] = mapped_column(Text)
