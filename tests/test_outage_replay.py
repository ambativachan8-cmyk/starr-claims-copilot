"""An answer given during an outage is not final, a failure says why, and dead links are
bounded. The clock is a stand-in, so minutes of waiting take no time."""

from xml.etree.ElementTree import ParseError

import httpx
import pytest
from fastapi.testclient import TestClient

from app import config, files, worker
from app.core import CoreFault
from app.database import SessionFactory, create_tables
from app.jobs import enqueue
from app.main import app
from app.models import EvalJob, Event


@pytest.fixture(autouse=True)
def empty_queue():
    create_tables()
    with SessionFactory.begin() as session:
        session.query(EvalJob).delete()


def saved(key):
    with SessionFactory() as session:
        return session.get(EvalJob, key)


def drain():
    while worker.run_one_job():
        pass


@pytest.fixture
def core(monkeypatch):
    """A core we can switch off, and a reader that finds one invoice in every claim."""
    state = dict(error=None, prior=None)

    def policy(number):
        if state["error"]:
            raise state["error"]
        return dict(PolicyNumber=number)

    def analyze(blobs, lookup, prior, save_image, progress, **_):
        assert all(blobs)
        state["prior"] = prior
        member = lookup()
        fields = dict(patient_name="Example", total_billed=900.0)
        result = dict(
            decision="approve" if member else "query",
            payable_amount=900 if member else 0,
            fields=fields,
            fraud_flags=["duplicate_bill"] if prior else [],
        )
        trace = dict(times=dict(ingest=0), lines=[], interpretation=dict(state="off"))
        return result, trace, ["invoice-1"]

    monkeypatch.setattr(worker.core, "policy", policy)
    monkeypatch.setattr(worker, "analyze", analyze)
    monkeypatch.setattr(worker, "download", lambda url: b"page")
    return state


REQUEST = ("OUTAGE-1", "P-1", True, ["https://files.example/1"])


@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectError("down"),
        CoreFault("SYSTEM_BUSY"),
        CoreFault("SOAP_FAULT"),
        CoreFault("NOT_CONFIGURED"),
        ParseError("not XML"),
    ],
)
def test_the_same_request_runs_again_after_a_core_outage(core, error):
    client = TestClient(app)
    body = dict(zip(("claim_id", "policy_number", "network", "files"), REQUEST))
    core["error"] = error
    url = client.post("/api/eval/claims", json=body).json()["status_url"]
    drain()
    first = client.get(url).json()
    assert (first["status"], first["result"]["decision"]) == ("ready", "query")

    core["error"] = None
    assert client.post("/api/eval/claims", json=body).json()["status_url"] == url
    assert client.get(url).json() == dict(status="queued", result=None)
    job = worker.claim_next_job()
    assert client.get(url).json() == dict(status="processing", result=None)
    # A third copy of the request leaves the running claim alone.
    enqueue(*REQUEST)
    assert saved(job.id).status == "processing"
    worker.process_job(job)
    again = client.get(url).json()
    assert (again["status"], again["result"]["payable_amount"]) == ("ready", 900)
    assert again["result"]["fraud_flags"] == []
    # The new answer had a policy record, so it is final.
    enqueue(*REQUEST)
    assert saved(job.id).status == "ready"


@pytest.mark.parametrize(
    "code", ["POLICY_NOT_FOUND", "INVALID_REQUEST", "POLICY_MISMATCH"]
)
def test_a_permanent_core_answer_is_reused(core, code):
    core["error"] = CoreFault(code)
    key = enqueue(*REQUEST)
    drain()
    assert enqueue(*REQUEST) == key
    job = saved(key)
    assert job.status == "ready" and job.result["decision"] == "query"
    assert job.trace["core_unavailable"] is False


def test_an_officer_decision_survives_the_same_request(core):
    core["error"] = httpx.ConnectError("down")
    key = enqueue(*REQUEST)
    drain()
    with SessionFactory.begin() as session:
        session.get(EvalJob, key).action = dict(decision="query", amount=0)
    enqueue(*REQUEST)
    job = saved(key)
    assert job.trace["core_unavailable"]
    assert job.status == "ready" and job.result and job.action


def test_an_upload_runs_again_from_its_saved_files(core):
    core["error"] = httpx.ConnectError("down")
    upload = ("OUTAGE-2", "P-1", True, [b"scan"])
    key = enqueue(*upload, channel="desk")
    drain()
    core["error"] = None
    assert enqueue(*upload, channel="desk") == key
    drain()
    assert saved(key).result["decision"] == "approve"


def test_a_claim_that_runs_again_still_owns_its_invoice(core):
    core["error"] = httpx.ConnectError("down")
    first = enqueue(*REQUEST)
    drain()
    enqueue("OUTAGE-3", "P-1", True, ["https://files.example/3"])
    drain()
    core["error"] = None
    enqueue(*REQUEST)
    # A new claim with the same invoice arrives and is read while the first one waits.
    late = enqueue("OUTAGE-4", "P-1", True, ["https://files.example/4"])
    with SessionFactory.begin() as session:
        session.get(EvalJob, first).attempts = 1
    worker.run_one_job()
    assert saved(late).status == "ready" and saved(first).status == "queued"
    assert core["prior"] == {"invoice-1": "OUTAGE-1"}
    drain()
    assert saved(first).result["fraud_flags"] == []


@pytest.mark.parametrize(
    "text,shown",
    [
        ("No readable page", "No readable page"),
        ("Page limit", "More than 50 pages"),
        ("File size", "A file is over 12 MB or the claim is over 64 MB"),
        (
            "https://files.example/1?signature=secret",
            "The documents could not be processed",
        ),
    ],
)
def test_a_failure_gives_a_reason_and_never_a_link(monkeypatch, text, shown):
    def fail(job):
        raise ValueError(text)

    monkeypatch.setattr(worker, "process_job", fail)
    key = enqueue(*REQUEST)
    drain()
    assert (saved(key).status, saved(key).error_message) == ("failed", shown)
    with SessionFactory() as session:
        events = session.query(Event).filter_by(job=key).all()
        assert events[-1].message == "Check documents · " + shown
    # A new try must not show the reason of the old one.
    enqueue(*REQUEST)
    assert saved(key).error_message is None


def test_one_malformed_link_does_not_lose_the_other_files(core, monkeypatch):
    seen = []

    def download(url):
        if "bad" in url:
            raise httpx.InvalidURL("Invalid port")
        return b"page"

    def analyze(blobs, *_, **__):
        seen.extend(blobs)
        raise ValueError("No readable page")

    monkeypatch.setattr(worker, "download", download)
    monkeypatch.setattr(worker, "analyze", analyze)
    enqueue("LINK-1", "P-1", True, ["https://bad.example/1", "https://a.example/2"])
    drain()
    assert seen == [b"", b"page"]


def test_a_stopped_claim_says_why():
    key = enqueue(*REQUEST)
    with SessionFactory.begin() as session:
        job = session.get(EvalJob, key)
        job.status, job.attempts = "processing", config.MAX_JOB_ATTEMPTS
    worker.recover()
    assert saved(key).error_message == "Stopped after repeated interruptions"


@pytest.fixture
def web(monkeypatch):
    """Hosts by name: dead ones cost the full connect timeout, slow ones 25 seconds."""
    clock = dict(now=0.0, asked=[], dead={"dead"})

    def spend(seconds):
        clock["now"] += seconds

    def fetch(url, attempt=0):
        host = url.split("/")[2].split(".")[0]
        clock["asked"].append(url)
        if host.rstrip("0123456789") in clock["dead"]:
            spend(12)
            raise httpx.ConnectTimeout("No answer")
        if host == "trickle":
            spend(30)
            raise ValueError("Download limit")
        spend(25)
        if url.endswith("busy"):
            raise httpx.ReadTimeout("No answer")
        return b"page"

    monkeypatch.setattr(files, "fetch", fetch)
    monkeypatch.setattr(files.time, "sleep", spend)
    monkeypatch.setattr(worker, "sleep", spend)
    monkeypatch.setattr(worker, "perf_counter", lambda: clock["now"])
    monkeypatch.setattr(config, "RETRY_WAIT_SECONDS", 5)
    return clock


def read_links(monkeypatch, links):
    """Run one claim to its end and return the job and the files its last try received."""
    received = []

    def analyze(blobs, lookup, prior, save_image, progress, **_):
        received[:] = []
        received.extend(blobs)
        result = dict(decision="query", payable_amount=0, fields={}, fraud_flags=[])
        trace = dict(times=dict(ingest=0), lines=[], interpretation=dict(state="off"))
        return result, trace, []

    monkeypatch.setattr(worker, "analyze", analyze)
    key = enqueue("LINKS-1", "P-1", True, links)
    drain()
    return saved(key), received


@pytest.mark.parametrize(
    "links,limit",
    [
        ([f"https://dead.example/{n}" for n in range(5)], 135),
        ([f"https://dead{n}.example/1" for n in range(50)], 255),
        ([f"https://trickle.example/{n}" for n in range(50)], 155),
    ],
)
def test_dead_links_cannot_hold_the_worker(web, monkeypatch, links, limit):
    job, _ = read_links(monkeypatch, links)
    assert job.status == "failed"
    assert job.error_message == "None of the files could be downloaded"
    assert web["now"] <= limit


def test_slow_files_and_files_after_a_dead_host_still_arrive(web, monkeypatch):
    links = ["https://dead.example/1", "https://slow.example/busy"]
    links += [f"https://slow.example/{n}" for n in range(8)]
    job, received = read_links(monkeypatch, links)
    assert job.status == "ready"
    assert received == [b"", b""] + [b"page"] * 8


def test_a_host_that_was_briefly_down_is_asked_again(web, monkeypatch):
    def back_up(seconds):
        web["now"] += seconds
        if seconds >= 5:
            web["dead"] = set()

    monkeypatch.setattr(worker, "sleep", back_up)
    job, received = read_links(
        monkeypatch, [f"https://dead.example/{n}" for n in range(3)]
    )
    assert (job.status, job.attempts) == ("ready", 2)
    assert received == [b"page"] * 3
