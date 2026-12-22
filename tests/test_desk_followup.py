"""What an officer sees after a cancelled login, a hospital reply or a failed claim."""

import threading

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app import config, desk
from app.database import SessionFactory, create_tables
from app.extract import combine
from app.main import app
from app.models import EvalJob, Event, new_job_id
from app.rules import adjudicate
from tests.test_rules import BILL, MEMBER, SUMMARY, documents

BROWSER = {"accept": "text/html,application/xhtml+xml,*/*;q=0.8"}
SWITCHED_OFF = "Sending is switched off"
FOLLOW_UP = "Record the outcome after the hospital replies"


@pytest.fixture
def client():
    create_tables()
    yield TestClient(app, base_url="http://127.0.0.1", follow_redirects=False)
    # Other test files share this database and count waiting and unsent claims.
    with SessionFactory.begin() as session:
        session.execute(delete(EvalJob).where(EvalJob.policy_number == "FOLLOW-UP"))


def add(**fields):
    key = new_job_id()
    values = dict(claim_id="FOLLOW", policy_number="FOLLOW-UP", file_urls=[], channel="desk")
    with SessionFactory.begin() as session:
        session.add(EvalJob(**values | dict(id=key, fingerprint=key) | fields))
    return key


def ready(**fields):
    docs = documents(BILL, SUMMARY)
    result, trace = adjudicate(combine(docs, MEMBER, {}), MEMBER, None)
    trace |= dict(docs=docs, times={})
    return add(status="ready", result=result, trace=trace, **fields)


def job(key):
    with SessionFactory() as session:
        return session.get(EvalJob, key)


def decide(client, key, decision, amount, replaces=""):
    reason = f"Because of {decision}"
    form = dict(decision=decision, amount=amount, reason=reason, replaces=replaces)
    return client.post(f"/review/{key}/action", data=form).status_code


def queried(client, **fields):
    key = ready(**fields)
    assert decide(client, key, "query", 100) == 303
    return key, job(key).action["request_id"]


def test_a_cancelled_login_shows_a_page_and_the_api_keeps_json(client, monkeypatch):
    monkeypatch.setattr(config, "PUBLIC_BASE_URL", "https://demo.example")
    monkeypatch.setattr(config, "OFFICERS", {"asha": "test-only"})
    for method, path in [("GET", "/"), ("GET", "/review/x"), ("POST", "/upload")]:
        page = client.request(method, path, headers=BROWSER)
        assert page.status_code == 401
        assert page.headers["www-authenticate"] == "Basic"
        assert "needs an officer login" in page.text and "README" in page.text
        assert "/static/desk.css" in page.text
    plain = client.get("/")
    assert plain.status_code == 401 and "Officer login" in plain.json()["detail"]
    assert plain.headers["www-authenticate"] == "Basic"
    wrong = client.get("/", headers=BROWSER, auth=("asha", "wrong"))
    assert wrong.status_code == 401
    assert client.get("/", headers=BROWSER, auth=("asha", "test-only")).is_success


def test_an_unknown_address_is_a_page_only_for_a_browser(client):
    page = client.get("/nothing-here", headers=BROWSER)
    assert page.status_code == 404 and "<h1>Not found</h1>" in page.text
    assert client.get("/nothing-here").json()["detail"]
    assert client.get("/api/eval/claims/unknown", headers=BROWSER).json()["detail"]


def test_the_page_says_why_a_decision_cannot_be_sent(client, monkeypatch):
    hook, uploaded = ready(channel="eval"), ready()
    reason = "evaluation API are never sent to the core"
    assert SWITCHED_OFF in client.get(f"/review/{hook}").text
    monkeypatch.setattr(config, "SOAP_WRITES", True)
    page = client.get(f"/review/{hook}").text
    assert reason in page and SWITCHED_OFF not in page
    page = client.get(f"/review/{uploaded}").text
    assert reason not in page and SWITCHED_OFF not in page


def test_the_outcome_replaces_an_unsent_query_and_keeps_its_history(client):
    key, first = queried(client)
    page = client.get(f"/review/{key}").text
    assert FOLLOW_UP in page and f'name="replaces" value="{first}"' in page
    # A second click, or a page opened before the query was saved, replaces nothing.
    assert decide(client, key, "reject", 0) == 409
    assert decide(client, key, "reject", 0, "another") == 409
    assert decide(client, key, "partial", 50, first) == 303
    saved = job(key).action
    assert (saved["decision"], saved["amount"]) == ("partial", 50)
    assert saved["request_id"] != first and saved["earlier"]["request_id"] == first
    page = client.get(f"/review/{key}").text
    assert "Because of query" in page and "Because of partial" in page
    assert FOLLOW_UP not in page


@pytest.mark.parametrize("decision,amount", [("approve", None), ("partial", 5), ("reject", 0)])
def test_every_other_decision_stays_final(client, decision, amount):
    key = ready()
    amount = int(job(key).result["fields"]["total_billed"]) if amount is None else amount
    assert decide(client, key, decision, amount) == 303
    saved = job(key).action
    assert FOLLOW_UP not in client.get(f"/review/{key}").text
    assert decide(client, key, "reject", 0, saved["request_id"]) == 409
    assert job(key).action == saved


@pytest.mark.parametrize("sync", ["Pending", "Check status", "Reconciled"])
def test_a_query_the_core_may_have_seen_stays_final(client, sync):
    key, first = queried(client, sync=sync)
    assert FOLLOW_UP not in client.get(f"/review/{key}").text
    assert decide(client, key, "reject", 0, first) == 409


def test_two_officers_cannot_both_replace_one_query(client, monkeypatch):
    key, first = queried(client)
    # Both requests pass the first check before either one writes.
    both = threading.Barrier(2, timeout=20)

    def meet():
        both.wait()
        return new_job_id()

    monkeypatch.setattr(desk, "new_job_id", meet)
    answers = {}

    def save(decision, amount):
        answers[decision] = decide(client, key, decision, amount, first)

    officers = [threading.Thread(target=save, args=a) for a in [("reject", 0), ("partial", 50)]]
    for officer in officers:
        officer.start()
    for officer in officers:
        officer.join()
    assert sorted(answers.values()) == [303, 409]
    assert answers[job(key).action["decision"]] == 303
    with SessionFactory() as session:
        found = session.scalars(select(Event.message).where(Event.job == key)).all()
    assert len(found) == 2


def test_a_query_sent_to_the_core_meanwhile_is_not_replaced(client, monkeypatch):
    key, first = queried(client)

    def sent_meanwhile():
        with SessionFactory.begin() as session:
            session.get(EvalJob, key).sync = "Pending"
        return new_job_id()

    monkeypatch.setattr(desk, "new_job_id", sent_meanwhile)
    assert decide(client, key, "reject", 0, first) == 409
    assert job(key).action["request_id"] == first


@pytest.mark.parametrize("reason", ["The PDF is <b>locked</b>", None])
def test_a_failed_claim_says_why_and_what_to_do(client, reason):
    key = add(status="failed", progress="Check documents", error_message=reason)
    with SessionFactory.begin() as session:
        session.add(Event(job=key, actor="system", message="Started attempt 1"))
    page = client.get(f"/review/{key}").text
    assert "<b>locked</b>" not in page and "None" not in page
    assert ("&lt;b&gt;locked" in page) == bool(reason)
    assert "Started attempt 1" in page
    assert "clearer or fewer files" in page and "by hand" in page


def test_the_queue_counts_failed_claims_as_waiting(client):
    def waiting():
        page = client.get("/")
        assert page.status_code == 200
        return int(page.text.split("</b> waiting for an officer")[0].split("<b>")[-1])

    before = waiting()
    add(claim_id="FAILED-1", status="failed", progress="Check documents")
    assert waiting() == before + 1
    add(status="failed", channel="history")
    add(status="processing")
    assert waiting() == before + 1
    row = client.get("/").text.split("FAILED-1</a>")[1].split("</tr>")[0]
    assert "Failed" in row and "Awaiting review" in row
