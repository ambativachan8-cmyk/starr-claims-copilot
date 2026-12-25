"""Exercise the entire officer path with an invented two-page PDF plus one image."""

import time

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app import config, worker
from app.combine import combine
from app.database import SessionFactory, create_tables
from app.files import target
from app.main import app
from app.models import EvalJob, new_job_id
from app.rules import adjudicate
from scripts.sample_policy import clause_texts
from tests.test_rules import BILL, MEMBER, SUMMARY, documents


def make_pdf(texts):
    with pymupdf.open() as doc:
        for text in texts:
            page = doc.new_page()
            page.insert_text((60, 70), text, fontsize=16, lineheight=1.65)
        return doc.tobytes(), page.get_pixmap().tobytes()


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1",
        "https://[::1]/",
        "https://127.0.0.1/",
        "https://169.254.169.254/",
        "http://[64:ff9b::a9fe:a9fe]/",
        "http://[::169.254.169.254]/",
        "https://10.0.0.2",
        "https://x@example.org",
    ],
)
def test_reject_nonpublic_urls(url):
    with pytest.raises(ValueError):
        target(url)


def test_new_documents_override_and_reconcile(monkeypatch, tmp_path):
    pdf, _ = make_pdf([SUMMARY, BILL])
    _, photo = make_pdf(["Prescription\nRx example"])
    lines = [f"{code} {text}" for code, text in clause_texts("SMART").items()]
    policy = pymupdf.open()
    policy.new_page().insert_textbox((40, 40, 560, 800), "\n".join(lines), fontsize=9)
    policy = policy.tobytes()
    (tmp_path / "smart_policy_wording.pdf").write_bytes(policy)
    monkeypatch.setattr(config, "POLICIES", str(tmp_path))
    monkeypatch.setattr(worker.core, "policy", lambda number: MEMBER)
    with TestClient(app) as client:
        response = client.post(
            "/upload",
            data={"claim": "TRAIN-91", "policy": "S-123"},
            files=[("files", ("random.pdf", pdf)), ("files", ("other.png", photo))],
        )
        assert response.status_code == 200
        path = response.url.path
        key = path.split("/")[-1]
        for _ in range(200):
            with SessionFactory() as session:
                record = session.get(EvalJob, key)
            if record.status in ("ready", "failed"):
                break
            time.sleep(0.1)
        assert record.status == "ready", record.error_message
        assert len(record.trace["docs"]) == 3
        assert record.result["payable_amount"] == 15300, record.trace["issues"]
        assert record.trace["lines"][0]["page"] == 1
        assert record.trace["policy"]["clauses"]["4.2"]["text"].startswith("If the insured stays")
        assert "₹15,300" in client.get(path).text
        assert (
            client.get(path + "/page/1?row=1").content
            != client.get(path + "/page/1").content
        )
        assert (
            "Largest deduction"
            in client.post(path + "/ask", data={"question": "Why this payment?"}).text
        )
        reply = client.post(
            path + "/ask", data={"question": "Why was nursing reduced?"}
        )
        assert "Nursing charges · billed" in reply.text
        assert (
            "couldn"
            in client.post(path + "/ask", data={"question": "unrelated geography"}).text
        )
        data = {
            "decision": "query",
            "amount": 15300,
            "reason": "Verify original receipt",
        }
        assert (
            client.post(
                path + "/action", data=data, headers={"origin": "https://other.example"}
            ).status_code
            == 403
        )
        assert (
            client.post(path + "/action", data={**data, "reason": "   "}).status_code
            == 422
        )
        # A slip shows a page that says what to change. The form is still open.
        for slip in (dict(decision="approve", amount=10), dict(amount="ten")):
            page = client.post(path + "/action", data=data | slip)
            assert page.status_code == 422 and "Nothing was saved" in page.text
        assert client.get("/review/unknown").text.startswith("<!doctype html>")
        assert client.get("/api/eval/claims/unknown").json()["detail"]
        saved = client.post(path + "/action", data=data)
        assert (
            "Overrode proposal" in saved.text
            and "Verify original receipt" in saved.text
        )
        assert client.post(path + "/action", data=data).status_code == 409
        assert client.post(path + "/sync").status_code == 409
        assert "Receipt to final decision" in client.get("/").text
        # A public desk may only send a limited number of decisions to the core.
        monkeypatch.setattr(config, "SOAP_WRITE_LIMIT", 0)
        monkeypatch.setattr(config, "SOAP_WRITES", True)
        refused = client.post(path + "/sync")
        assert refused.status_code == 409 and "limit" in refused.text
        monkeypatch.setattr(config, "SOAP_WRITES", False)
    calls = []
    monkeypatch.setattr(config, "SOAP_WRITES", True)

    def push(claim, action):
        calls.append(action["request_id"])
        return {"ReferenceNumber": "TEST"}

    monkeypatch.setattr(worker.core, "push", push)
    for reference, expected in [("OTHER", "Check status"), ("TEST", "Reconciled")]:
        monkeypatch.setattr(
            worker.core,
            "status",
            lambda claim: dict(
                ReferenceNumber=reference, Status="DECIDED", PayableAmount="15300"
            ),
        )
        with SessionFactory.begin() as session:
            session.get(EvalJob, key).sync = "Pending"
        assert worker.reconcile_one()
        with SessionFactory() as session:
            reviewed = session.get(EvalJob, key)
            assert reviewed.sync == expected
            assert reviewed.result["decision"] == "partial"
    assert len(calls) == 1
    with TestClient(app) as client:
        page = client.get(f"/review/{key}").text
    assert "The core holds decided · ₹15,300 · reference TEST" in page


def test_private_desk_and_public_hook(monkeypatch):
    monkeypatch.setattr(config, "PUBLIC_BASE_URL", "https://demo.example")
    with TestClient(app) as client:
        assert client.get("/").status_code == 401
        assert client.get("/health").status_code == 200
        assert client.post("/api/eval/claims", json={}).status_code == 422


def test_recover_and_bound_retries(monkeypatch):
    from app.database import create_tables
    from app.jobs import enqueue

    create_tables()
    key = enqueue("TRAIN-RETRY", "P", True, ["https://example.org/a"])
    assert worker.claim_next_job().id == key
    worker.recover()

    def fail(_):
        raise TimeoutError("Never expose signed URL or sensitive details")

    monkeypatch.setattr(worker, "process_job", fail)
    assert worker.run_one_job() and worker.run_one_job()
    with SessionFactory() as session:
        job = session.get(EvalJob, key)
        assert (job.status, job.attempts, job.error_message) == (
            "failed",
            3,
            "TimeoutError",
        )
        assert not job.file_urls


@pytest.mark.parametrize("proposal, mode", [("approve", "Accepted"), ("query", "Overrode")])
def test_officer_can_approve_without_incidentals(proposal, mode):
    """The same amount is right whether the desk proposed it or first asked a question."""
    create_tables()
    key = new_job_id()
    result = dict(
        decision=proposal,
        payable_amount=9900,
        fields=dict.fromkeys(
            ("patient_name", "admission_date", "discharge_date", "diagnosis")
        )
        | {"total_billed": 10000.0},
        fraud_flags=[],
    )
    with SessionFactory.begin() as session:
        session.add(
            EvalJob(
                id=key,
                fingerprint=key,
                claim_id="ACCEPT",
                policy_number="P",
                file_urls=[],
                channel="desk",
                status="ready",
                result=result,
                trace=dict(
                    times={},
                    lines=[
                        dict(amount=9900.0, codes=["2.1"]),
                        dict(amount=100.0, codes=["5.1"]),
                    ],
                ),
            )
        )
    client = TestClient(app, base_url="http://127.0.0.1", follow_redirects=False)
    form = dict(decision="approve", reason="Checked against the pages")
    path = f"/review/{key}/action"
    assert client.post(path, data=form | {"amount": 9800}).status_code == 422
    assert client.post(path, data=form | {"amount": 9900}).status_code == 303
    with SessionFactory() as session:
        assert session.get(EvalJob, key).action["mode"] == mode


NO_RATE = BILL.replace("Room: Single @ Rs 10,000/day x 2\n", "")
SPLIT_STAY = "General ward 9,000.00\nICU charges 11,000.00"


@pytest.mark.parametrize(
    "bill,summary,member",
    [
        (NO_RATE.replace("Room rent 20,000.00", SPLIT_STAY), SUMMARY, 1),
        (NO_RATE.replace("Room rent 20,000.00", "Ward: General"), SUMMARY, 1),
        (BILL, "", 1),
        ("", "", 0),
    ],
)
def test_the_officer_can_open_and_question_a_messy_claim(bill, summary, member):
    member = MEMBER if member else None
    docs = documents(bill, summary)
    result, trace = adjudicate(combine(docs, member, {}), member, None)
    key = new_job_id()
    with TestClient(app, base_url="http://127.0.0.1") as client:
        with SessionFactory.begin() as session:
            session.add(
                EvalJob(
                    id=key,
                    fingerprint=key,
                    claim_id="MESSY",
                    policy_number="S-123",
                    file_urls=[],
                    network=True,
                    channel="desk",
                    status="ready",
                    result=result,
                    trace=trace | dict(docs=docs, times={}),
                )
            )
        assert client.get(f"/review/{key}").status_code == 200
        asked = client.post(f"/review/{key}/ask", data=dict(question="Which room?"))
        assert asked.status_code == 200


def test_the_officer_sees_both_quotes_and_model_text_is_never_markup():
    docs = documents(BILL, SUMMARY)
    words = dict(policy="hysterectomy", record="<script>NDVH</script>")
    reading = dict(state="Read", readings=[], care={"3.2": words})
    result, trace = adjudicate(combine(docs, MEMBER, {}), MEMBER, None, reading)
    assert result["decision"] == "query"
    key = new_job_id()
    with TestClient(app, base_url="http://127.0.0.1") as client:
        with SessionFactory.begin() as session:
            session.add(
                EvalJob(
                    id=key,
                    fingerprint=key,
                    claim_id="CARE",
                    policy_number="S-123",
                    file_urls=[],
                    network=True,
                    channel="desk",
                    status="ready",
                    result=result,
                    trace=trace | dict(docs=docs, times={}),
                )
            )
        page = client.get(f"/review/{key}").text
    assert "“hysterectomy”" in page and "&lt;script&gt;NDVH" in page
    assert "<script>NDVH" not in page


def test_a_public_desk_allows_https_only(monkeypatch):
    client = TestClient(app)
    assert "strict-transport-security" not in client.get("/health").headers
    monkeypatch.setattr(config, "PUBLIC_BASE_URL", "https://desk.example")
    assert "strict-transport-security" in client.get("/health").headers
