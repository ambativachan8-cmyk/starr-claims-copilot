"""The headline when a bill was not fully read, and the turnaround summary of the queue."""

import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app import config, desk
from app.combine import combine
from app.database import SessionFactory, create_tables
from app.main import app
from app.models import EvalJob, new_job_id
from app.readings import unclear
from app.rules import adjudicate
from tests.test_rules import BILL, MEMBER, SUMMARY, documents

OPEN = "<h2>Amount not confirmed</h2>"
SHORT_ROW = "Bill rows could not all be read, so check the total"


@pytest.fixture
def client():
    create_tables()
    with SessionFactory.begin() as session:
        session.execute(delete(EvalJob))
    yield TestClient(app, base_url="http://127.0.0.1", follow_redirects=False)
    with SessionFactory.begin() as session:
        session.execute(delete(EvalJob))


def add(issues=None, flags=None, hours=None, final="partial", mode="Accepted", **fields):
    docs = documents(BILL, SUMMARY)
    result, trace = adjudicate(combine(docs, MEMBER, {}), MEMBER, None)
    trace |= dict(docs=docs, times={}, issues=issues or [])
    result |= dict(fraud_flags=flags or [], decision=fields.pop("proposal", "partial"))
    key, received = new_job_id(), datetime(2026, 12, 1, tzinfo=timezone.utc)
    if hours is not None:
        at = (received + timedelta(hours=hours)).isoformat()
        action = dict(decision=final, amount=100, mode=mode, reason="Seen", at=at)
        action |= dict(request_id=key, adjustment=0, officer="asha")
        fields["action"] = action
    values = dict(claim_id="CLEAR", policy_number="P", file_urls=[], channel="desk")
    values |= dict(status="ready", result=result, trace=trace, created_at=received)
    with SessionFactory.begin() as session:
        session.add(EvalJob(**values | dict(id=key, fingerprint=key) | fields))
    return key


def summary(client, auth=None):
    text = client.get("/", auth=auth).text.split('id="turnaround">')[1].split("</div>")[0]
    return re.sub(r"<[^>]+>", " ", text).split()


@pytest.mark.parametrize(
    "issues, flags, confirmed",
    [
        ([], [], True),
        (["Conflicting diagnosis"], [], True),
        (["Verify bill number"], ["duplicate_bill"], True),
        ([], ["total_mismatch"], False),
        (["The bill total was not found from page 1 on. Ask for the page that prints it"], [], False),
        ([SHORT_ROW], [], False),
        (["Unreadable bill row"], [], False),
        ([unclear("The bill amount for Pharmacy", dict(page=0))], [], False),
        (["A bill row where quantity × rate is not its amount"], [], False),
        (["File 2, page 3 could not be read"], [], False),
        (["Unmapped item: "], [], False),
        (["Unmapped item: Attendant charges"], [], True),
    ],
)
def test_the_headline_shows_an_amount_only_when_the_bill_was_read(client, issues, flags, confirmed):
    page = client.get("/review/" + add(issues, flags, proposal="query")).text
    top = page.split('class="proposal"')[1].split('class="bar"')[0]
    assert (OPEN in top) is not confirmed
    amount = re.search(r"<(h2|small)>₹[\d,]+(.*?)</\1>", top)
    assert amount[1] == ("h2" if confirmed else "small")
    assert amount[2] == ("" if confirmed else " payable on what was read so far")


def test_a_bill_without_any_amount_is_not_confirmed(client):
    key = add(proposal="query")
    with SessionFactory.begin() as session:
        job = session.get(EvalJob, key)
        job.result = job.result | dict(fields=job.result["fields"] | dict(total_billed=None))
    assert OPEN in client.get(f"/review/{key}").text


def test_an_officers_final_decision_settles_the_headline(client):
    assert OPEN in client.get("/review/" + add([SHORT_ROW], hours=1, final="query")).text
    assert OPEN not in client.get("/review/" + add([SHORT_ROW], hours=1)).text


def test_the_api_answer_does_not_change(client, monkeypatch):
    monkeypatch.setattr(config, "EVAL_HOOK_ENABLED", True)
    key = add([SHORT_ROW], ["total_mismatch"], channel="eval", proposal="query")
    client.get(f"/review/{key}")
    with SessionFactory() as session:
        stored = session.get(EvalJob, key).result
    assert client.get(f"/api/eval/claims/{key}").json()["result"] == stored
    assert set(stored) == {"decision", "payable_amount", "fields", "fraud_flags", "claim_type"}


def test_turnaround_ends_at_the_final_decision(client):
    assert summary(client)[-5:] == "0 not final — overridden".split()
    for hours in range(1, 11):
        add(hours=hours, mode="Overrode" if hours < 3 else "Accepted")
    add(hours=90, final="query", mode="Overrode")  # still waits for its outcome
    add(status="processing", result=None, trace=None)
    add(hours=900, channel="history")
    # Median of 1 to 10 hours is 5.5. One claim is the slowest 10% of ten, and took 10.
    assert " ".join(summary(client)) == (
        "Receipt to final decision 5.5 hours median · slowest 10% from 10.0 hours "
        "2 not final 20% overridden · 2 of 10"
    )


def test_answering_a_query_is_not_an_override(client):
    add(hours=1, proposal="query", mode="Overrode")
    assert summary(client)[-2:] == ["—", "overridden"]
    add(hours=1, mode="Overrode")
    add(hours=1)
    assert " ".join(summary(client)).endswith("50% overridden · 1 of 2")


def test_a_query_that_got_its_outcome_counts_from_receipt(client):
    key = add(proposal="query")
    form = dict(decision="query", amount=100, reason="Ask the hospital", replaces="")
    assert client.post(f"/review/{key}/action", data=form).status_code == 303
    assert "1 not final" in " ".join(summary(client))
    with SessionFactory() as session:
        form |= dict(decision="reject", amount=0, replaces=session.get(EvalJob, key).action["request_id"])
    assert client.post(f"/review/{key}/action", data=form).status_code == 303
    text = " ".join(summary(client))
    assert "0 not final" in text and "days" in text


def test_turnaround_covers_more_than_the_latest_150_and_one_side_only(client, monkeypatch):
    monkeypatch.setattr(config, "OFFICERS", {"asha": "a-pass", "evaluator": "e-pass"})
    for _ in range(155):
        add(hours=1)
    add(hours=5, channel="trial")
    assert "155 of" not in " ".join(summary(client, ("evaluator", "e-pass")))
    assert "0 of 155" in " ".join(summary(client, ("asha", "a-pass")))
    assert "decision 5.0 hours median" in " ".join(summary(client, ("evaluator", "e-pass")))


@pytest.mark.parametrize(
    "seconds, text",
    [(30, "0.5 min"), (7199, "120.0 min"), (7200, "2.0 hours"), (172800, "2.0 days")],
)
def test_a_waiting_time_uses_a_readable_unit(seconds, text):
    assert desk.span(seconds) == text
