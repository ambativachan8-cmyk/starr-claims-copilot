"""Every pytest process gets its own folder and database, and every test an empty one.

So test files can run in any order, or at the same time in separate processes. The settings
are fixed here because a developer's own .env must never reach a real core or a paid model.
"""

import os
import tempfile
from pathlib import Path

import pytest

root = Path(tempfile.mkdtemp(prefix="starr-tests-"))
os.environ.update(
    STARR_STATE=str(root),
    DATABASE_URL="sqlite:///" + (root / "test.db").as_posix(),
    EVAL_HOOK_ENABLED="true",
    WORKER_POLL_SECONDS="0.03",
    RETRY_WAIT_SECONDS="0",
    SOAP_WRITES="false",
    SOAP_WRITE_LIMIT="",
    SOAP_USER="",
    SOAP_PASSWORD="",
    CORE_URL="http://127.0.0.1:9/core",
    LLM_ENABLED="false",
    VISION_ENABLED="false",
    READER_URL="",
    READER_MODEL="",
    READER_KEY="",
    READER_ROLE="",
    PUBLIC_BASE_URL="",
    OFFICER_PASSWORD="",
    OFFICERS="",
    EVALUATOR_PASSWORD="",
    LOCAL_FIXTURES="",
)


@pytest.fixture(autouse=True)
def fresh_service():
    from app import clauses, desk
    from app.database import SessionFactory, create_tables
    from app.models import EvalJob, Event

    create_tables()
    with SessionFactory.begin() as session:
        session.query(EvalJob).delete()
        session.query(Event).delete()
    desk.WRONG_LOGINS.clear()
    clauses.LEDGER.unlink(missing_ok=True)
    clauses.silence.update(count=0, until=0.0)
