"""Each test pins a fault or a new promise of the service, reproduced on 23 Dec, round 8."""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app import config, desk, worker
from app.database import SessionFactory, engine
from app.extract import combine
from app.jobs import enqueue
from app.main import app
from app.models import EvalJob, Event, new_job_id
from app.rules import adjudicate
from scripts import backfill
from tests.test_rules import BILL, MEMBER, SUMMARY, documents


@pytest.mark.parametrize("turn", [1, 2])
def test_every_test_starts_with_no_claims(turn):
    with SessionFactory() as session:
        assert session.query(EvalJob).count() == 0
    enqueue(f"LEFT-BEHIND-{turn}", "P", True, ["https://example.org/a"])


def job(key):
    with SessionFactory() as session:
        return session.get(EvalJob, key)


def add(**fields):
    """A claim that was read and waits for a decision, straight into the database."""
    docs = documents(BILL, SUMMARY)
    result, trace = adjudicate(combine(docs, MEMBER, {}), MEMBER, None)
    key = new_job_id()
    values = dict(claim_id="CLAIM", policy_number="P", file_urls=[], channel="desk")
    values |= dict(status="ready", result=result, trace=trace | dict(docs=docs, times={}))
    with SessionFactory.begin() as session:
        session.add(EvalJob(**values | dict(id=key, fingerprint=key) | fields))
    return key


DECISION = dict(decision="query", amount=100, reason="Checked the papers")


@pytest.fixture
def people(monkeypatch):
    """The officer and the evaluator, each in a browser that is signed in."""
    monkeypatch.setattr(config, "OFFICERS", dict(officer="test-one", evaluator="test-two"))
    browsers = [TestClient(app, follow_redirects=False) for _ in config.OFFICERS]
    for browser, login in zip(browsers, config.OFFICERS.items()):
        browser.auth = login
    return browsers


def test_there_is_no_evaluator_until_a_password_is_set():
    program = "from app import config; print(sorted(config.OFFICERS))"
    for password, expected in (("", "['officer']"), ("test", "['evaluator', 'officer']")):
        settings = dict(EVALUATOR_PASSWORD=password, OFFICER_PASSWORD="test")
        shown = subprocess.run(
            [sys.executable, "-c", program], env=os.environ | settings, capture_output=True
        )
        assert shown.stdout.decode().strip() == expected


def test_an_empty_password_never_opens_the_evaluator_desk(monkeypatch):
    monkeypatch.setattr(config, "OFFICERS", dict(officer="test-one"))
    assert TestClient(app).get("/", auth=("evaluator", "")).status_code == 401


def test_each_side_of_the_desk_cannot_reach_the_other(people):
    officer, evaluator = people
    hidden = {evaluator: add(claim_id="REAL-1"), officer: add(claim_id="TRIAL-1", channel="trial")}
    more = [add(claim_id="REAL-2", channel=c) for c in ("eval", "history")]
    # Every address that names a claim, so a page added later is covered too.
    routes = [
        (method, route.path.replace("{key}", "KEY").replace("{page}", "0"))
        for route in desk.router.routes
        if "{key}" in route.path
        for method in route.methods
    ]
    assert len(routes) >= 5
    for person, key in [*hidden.items(), *((evaluator, key) for key in more)]:
        for method, path in routes:
            form = DECISION | dict(question="Why?") if method == "POST" else None
            reply = person.request(method, path.replace("KEY", key), data=form)
            assert reply.status_code == 404, (method, path)
        assert job(key).action is None and job(key).sync == "Not sent"
    assert "REAL-1" in officer.get("/").text and "TRIAL-1" not in officer.get("/").text
    page = evaluator.get("/").text
    assert "TRIAL-1" in page and "REAL-" not in page and "<b>1</b> waiting" in page


def upload(person, claim="CLM001", content=b"scan"):
    form = dict(claim=claim, policy="P", network="true")
    return person.post("/upload", data=form, files=[("files", ("a.pdf", content))])


def test_what_the_evaluator_does_is_recorded_under_that_name(people):
    _, evaluator = people
    key = upload(evaluator).headers["location"].split("/")[-1]
    # Its own name for the claim, so it can never be mistaken for a real one in the core.
    assert (job(key).channel, job(key).claim_id) == ("trial", "TRIAL-CLM001")
    ready = add(channel="trial")
    assert evaluator.post(f"/review/{ready}/action", data=DECISION).status_code == 303
    assert job(ready).action["officer"] == "evaluator"
    with SessionFactory() as session:
        assert session.query(Event).filter_by(job=ready, actor="evaluator").count() == 1
    assert "Evaluator" in evaluator.get(f"/review/{ready}").text


def test_the_evaluator_cannot_fill_the_disk(people, monkeypatch):
    officer, evaluator = people
    monkeypatch.setattr(desk, "TRIAL_LIMIT", 2)
    replies = [upload(evaluator, f"C{n}").status_code for n in range(3)]
    assert replies == [303, 303, 409]
    assert upload(officer).status_code == 303


def test_trial_claims_neither_see_nor_own_real_invoices():
    add(claim_id="SECRET-1", channel="history", bills=["invoice-1"])
    add(claim_id="TRIAL-1", channel="trial", bills=["invoice-2"])
    later = {channel: job(add(channel=channel)) for channel in ("trial", "eval", "desk")}
    with SessionFactory() as session:
        seen = {c: worker.earlier_invoices(session, claim) for c, claim in later.items()}
    # A judge would learn a real claim ID from "already claimed under SECRET-1".
    assert seen["trial"] == {"invoice-2": "TRIAL-1"}
    assert seen["eval"] == seen["desk"] == {"invoice-1": "SECRET-1"}


def test_the_evaluator_shares_one_write_limit_that_outlives_a_restart(people, monkeypatch):
    officer, evaluator = people
    monkeypatch.setattr(config, "SOAP_WRITES", True)
    monkeypatch.setattr(config, "SOAP_WRITE_LIMIT", 3)
    action = dict(decision="partial", amount=5, officer="evaluator", mode="Overrode", reason="x")

    def decided(claim_id, channel="trial"):
        return add(claim_id=claim_id, channel=channel, action=action | dict(request_id=claim_id))

    real, trials = decided("REAL", "desk"), [decided(f"TRIAL-{n}") for n in range(6)]
    assert officer.post(f"/review/{real}/sync").status_code == 303
    # Every claim is clicked four times at once.
    with ThreadPoolExecutor(8) as pool:
        replies = pool.map(lambda k: evaluator.post(f"/review/{k}/sync").status_code, trials * 4)
    assert sorted(replies) == [303] * 2 + [409] * 22

    sent = []

    def lost(claim_id, action):
        sent.append(action["request_id"])
        raise ConnectionError("The receipt was lost")

    monkeypatch.setattr(worker.core, "push", lost)
    while worker.reconcile_one():
        pass
    engine.dispose()  # A restart. Only the database remembers.
    worker.recover()
    unsent = [key for key in trials if job(key).sync == "Not sent"]
    assert {evaluator.post(f"/review/{key}/sync").status_code for key in unsent} == {409}
    # Asking again about a lost receipt repeats the same request, never a new decision.
    for key in set(trials) - set(unsent):
        assert evaluator.post(f"/review/{key}/sync").status_code == 303
    while worker.reconcile_one():
        pass
    assert len(sent) == 5 and len(set(sent)) == 3


def test_a_few_claims_of_the_pack_can_fill_the_evaluator_desk(tmp_path, monkeypatch):
    names = ["CLM001", "CLM002"]
    for name in names:
        (tmp_path / "claims" / name).mkdir(parents=True)
        (tmp_path / "claims" / name / "a.jpg").write_bytes(name.encode())
    index = [dict(claim_id=name, policy_number="P", files=["a.jpg"]) for name in names]
    (tmp_path / "claims_index.json").write_text(json.dumps(index))
    command = f"backfill --pack {tmp_path.as_posix()} --channel trial --only CLM002"
    monkeypatch.setattr(sys, "argv", command.split())
    backfill.main()
    with SessionFactory() as session:
        (claim,) = session.query(EvalJob)
    assert (claim.channel, claim.claim_id) == ("trial", "TRIAL-CLM002")
