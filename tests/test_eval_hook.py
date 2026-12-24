import time
from contextlib import nullcontext

from fastapi.testclient import TestClient

from app import config
from app.main import app
from scripts import probe

CLAIM_BODY = {
    "claim_id": "TEST-1",
    "policy_number": "POL-TEST",
    "files": ["https://example.com/page1.jpg"],
    "network": True,
}


def wait_until_finished(client: TestClient, status_url: str) -> dict:
    for _ in range(100):
        body = client.get(status_url).json()
        if body["status"] in ("ready", "failed"):
            return body
        time.sleep(0.05)
    raise AssertionError("job never finished")


def test_submit_returns_status_url_and_job_becomes_ready(monkeypatch):
    from tests.test_rules import BILL, SUMMARY, MEMBER, documents
    from scripts.sample_policy import policy
    from app import worker, pipeline

    monkeypatch.setattr(worker, "download", lambda url: b"example")
    monkeypatch.setattr(worker.core, "policy", lambda number: MEMBER)
    monkeypatch.setattr(pipeline, "render", lambda data: [None, None])
    monkeypatch.setattr(
        pipeline,
        "read_document",
        lambda image, page: (documents(BILL, SUMMARY)[page], b"page"),
    )
    monkeypatch.setattr(
        pipeline,
        "wording",
        lambda directory, plan: policy(plan),
    )
    with TestClient(app) as client:  # 'with' runs startup, so the worker is running
        response = client.post("/api/eval/claims", json=CLAIM_BODY)
        assert response.status_code == 200
        status_url = response.json()["status_url"]
        assert "/api/eval/claims/" in status_url

        body = wait_until_finished(client, status_url)
        assert body["status"] == "ready"
        result = body["result"]
        assert result["decision"] == "partial"
        assert result["payable_amount"] == 15300
        assert (
            client.post("/api/eval/claims", json=CLAIM_BODY).json() == response.json()
        )
        assert set(result["fields"]) == {
            "patient_name",
            "admission_date",
            "discharge_date",
            "diagnosis",
            "total_billed",
        }
        assert result["fraud_flags"] == []
        assert result["claim_type"] == "inpatient"
        # The check that the README offers for a live desk must accept the same answer.
        monkeypatch.setattr(probe.httpx, "Client", lambda **_: nullcontext(client))
        assert probe.probe("http://testserver", CLAIM_BODY) == result


def test_unknown_job_is_404():
    with TestClient(app) as client:
        assert client.get("/api/eval/claims/does-not-exist").status_code == 404


def test_missing_field_is_rejected():
    with TestClient(app) as client:
        response = client.post("/api/eval/claims", json={"claim_id": "TEST-1"})
        assert response.status_code == 422


def test_hook_hidden_when_flag_off(monkeypatch):
    monkeypatch.setattr(config, "EVAL_HOOK_ENABLED", False)
    with TestClient(app) as client:
        assert client.post("/api/eval/claims", json=CLAIM_BODY).status_code == 404
