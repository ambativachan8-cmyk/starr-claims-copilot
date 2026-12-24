"""Each test pins a fault or a new promise of the service, reproduced on 23 Dec, round 8."""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app import config, desk, worker
from app.combine import combine
from app.database import SessionFactory, engine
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
            form = DECISION | dict(question="Why?", in_network="true") if method == "POST" else None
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


def test_two_workers_never_take_the_same_claim():
    for n in range(20):
        enqueue(f"RACE-{n}", "P", True, [f"https://example.org/{n}"])

    def waiting():
        with SessionFactory() as session:
            return session.query(EvalJob).filter_by(status="queued").count()

    def work(_):
        while waiting():
            yield worker.claim_next_job()

    with ThreadPoolExecutor(6) as pool:
        taken = [t for part in pool.map(lambda n: list(work(n)), range(6)) for t in part if t]
    assert len(taken) == len({claim.id for claim in taken}) == 20
    assert {job(claim.id).attempts for claim in taken} == {1}


def reading(decision="approve", bills=(), during=lambda: None):
    """Stands in for reading the papers. Something else may happen while they are read."""

    def analyze(blobs, lookup, prior, save_image, progress, **_):
        copied = ["duplicate_bill"] if set(bills) & set(prior) else []
        result = dict(decision="query" if copied else decision, payable_amount=100)
        result |= dict(fraud_flags=copied, fields=dict(patient_name="Asha", total_billed=100))
        trace = dict(times=dict(ingest=0), lines=[], interpretation=dict(state="off"))
        during()
        return result, trace | dict(notes=[], needed=[], member={}), list(bills)

    return analyze


def received(claim_id, link="a"):
    return enqueue(claim_id, "P", True, [f"https://example.org/{claim_id}/{link}"])


def flags(key):
    return job(key).result["fraud_flags"]


@pytest.mark.parametrize("fails", [False, True])
def test_a_worker_that_was_replaced_cannot_overwrite_the_answer(monkeypatch, fails):
    """A second process starts while the first still reads. Its restart takes the claim over."""
    key = received("TAKEN-OVER")

    def second_process():
        monkeypatch.setattr(worker, "analyze", reading("partial"))
        worker.recover()
        assert worker.run_one_job()
        with SessionFactory.begin() as session:
            session.get(EvalJob, key).action = dict(decision="partial", amount=100)
        if fails:
            raise ValueError("No readable page")

    monkeypatch.setattr(worker, "analyze", reading("approve", during=second_process))
    worker.run_one_job()
    assert (job(key).status, job(key).result["decision"]) == ("ready", "partial")


def test_a_copy_paid_while_this_claim_was_being_read_is_noticed(monkeypatch):
    first, second = received("FIRST"), received("SECOND")
    monkeypatch.setattr(worker, "analyze", reading(bills=["inv1"]))
    with SessionFactory() as session:
        worker.process_job(session.get(EvalJob, second))

    def officer_pays():
        desk_client = TestClient(app, base_url="http://127.0.0.1", follow_redirects=False)
        form = dict(decision="approve", amount=100, reason="Checked the papers")
        assert desk_client.post(f"/review/{second}/action", data=form).status_code == 303

    monkeypatch.setattr(worker, "analyze", reading(bills=["inv1"], during=officer_pays))
    worker.run_one_job()
    assert flags(first) == ["duplicate_bill"] and job(first).result["decision"] == "query"
    assert "Invoice already claimed under SECOND" in job(first).trace["notes"]


def test_past_claims_that_are_read_late_still_expose_a_copy(monkeypatch):
    """On a new server live claims go first, so the history is read after them."""
    monkeypatch.setattr(worker, "analyze", reading(bills=["inv1"]))
    past = enqueue("PAST", "P", True, [b"scan"], channel="history")
    live = received("LIVE")
    trial = enqueue("MINE", "P", True, [b"scan"], channel="trial")
    while worker.run_one_job():
        pass
    assert flags(live) == ["duplicate_bill"]
    assert "Invoice already claimed under PAST" in job(live).trace["notes"]
    assert flags(past) == flags(trial) == []


@pytest.mark.parametrize("read_first", ["again", "second"])
def test_a_claim_sent_again_with_fresh_links_keeps_its_place(monkeypatch, read_first):
    """Signed links expire. The hospital sends the first claim again, after another one."""
    first = received("FIRST")
    monkeypatch.setattr(worker, "analyze", reading(during=lambda: 1 / 0))
    monkeypatch.setattr(config, "MAX_JOB_ATTEMPTS", 1)
    worker.run_one_job()
    assert job(first).status == "failed"
    keys = dict(second=received("SECOND"), again=received("FIRST", "fresh"))
    monkeypatch.setattr(worker, "analyze", reading(bills=["inv1"]))
    for name in sorted(keys, key=lambda name: name != read_first):
        with SessionFactory() as session:
            worker.process_job(session.get(EvalJob, keys[name]))
    assert flags(keys["again"]) == [] and flags(keys["second"]) == ["duplicate_bill"]


def test_new_papers_of_an_old_claim_do_not_take_over_an_invoice(monkeypatch):
    """The first claim was read, with another invoice. Now it presents the second one's."""
    keys = []
    for claim, link, invoice in (("OLD", "a", "x"), ("OWNER", "a", "y"), ("OLD", "b", "y")):
        keys.append(received(claim, link))
        monkeypatch.setattr(worker, "analyze", reading(bills=[invoice]))
        worker.run_one_job()
    assert [flags(key) for key in keys] == [[], [], ["duplicate_bill"]]


SENT = dict(decision="partial", amount=100, request_id="one", officer="asha", mode="Accepted")


def test_a_second_worker_cannot_undo_a_reconciled_decision(monkeypatch):
    monkeypatch.setattr(config, "SOAP_WRITES", True)
    key = add(action=SENT, sync="Pending")

    def the_other_worker_was_faster(claim_id, action):
        with SessionFactory.begin() as session:
            other = session.get(EvalJob, key)
            other.sync, other.receipt = "Reconciled", dict(submission={})
        raise ConnectionError("Lost")

    monkeypatch.setattr(worker.core, "push", the_other_worker_was_faster)
    worker.reconcile_one()
    assert job(key).sync == "Reconciled" and job(key).receipt == dict(submission={})


def test_a_core_that_never_finishes_its_answer_cannot_hold_the_worker():
    """Fifteen letters a minute never reach a timeout. Docker restarts the ended process."""
    program = """
import time
from app import config, worker
config.SOAP_WRITES = True
worker.STUCK_SECONDS = 1
worker.core.push = lambda *_: time.sleep(30)
worker.reconcile_one()
"""
    key = add(action=SENT, sync="Pending")
    ended = subprocess.run([sys.executable, "-c", program], timeout=20, capture_output=True)
    assert ended.returncode == 1 and b"Timeout" in ended.stderr
    assert job(key).sync == "Pending"
