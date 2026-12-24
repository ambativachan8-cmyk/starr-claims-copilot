"""Each test pins a defect that an outside review reproduced on 23 Dec."""

import io
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from socketserver import StreamRequestHandler, ThreadingTCPServer
from threading import Event, Thread
from time import monotonic, sleep

import httpx
import numpy as np
import pymupdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app import clauses, config, desk, files, pages, vision, worker
from app.core import Core, CoreFault
from app.database import SessionFactory, create_tables
from app.jobs import enqueue
from app.main import app
from app.models import EvalJob, new_job_id


def saved(image, kind, **options):
    file = io.BytesIO()
    image.save(file, kind, **options)
    return file.getvalue()


def test_ordinary_phone_photos_and_scanner_files_can_be_read():
    # Many phones store a second small picture, such as a brightness map, in one JPEG.
    for kind, count in (("MPO", 1), ("TIFF", 2)):
        first, second = (Image.new("L", size, 255) for size in ((1200, 1600), (300, 400)))
        file = saved(first, kind, save_all=True, append_images=[second])
        assert len(list(pages.render(file))) == count
    # 50 megapixels, held sideways, so the phone notes the turn beside the picture.
    turned = Image.Exif()
    turned[0x0112] = 6
    large = saved(Image.new("L", (8160, 6120), 255), "JPEG", exif=turned)
    (image,) = pages.render(large)
    assert image.shape[0] > image.shape[1] and image.dtype == np.uint8


def pdf(drawing):
    with pymupdf.open() as doc:
        xref = doc.get_new_xref()
        page = doc.new_page()
        doc.update_object(xref, "<<>>")
        doc.update_stream(xref, drawing)
        doc.xref_set_key(page.xref, "Contents", f"{xref} 0 R")
        return doc.tobytes(deflate=True)


def test_a_pdf_may_start_with_a_blank_line():
    assert len(list(pages.render(b"\r\n" + pdf(b"0 0 9 9 re f")))) == 1


def test_a_hostile_pdf_cannot_hold_the_service(monkeypatch):
    good = pdf(b"0 0 9 9 re f")
    pages.render(good)
    # Under a kilobyte, yet it paints the whole page 100,000 times.
    monkeypatch.setattr(pages, "PDF_SECONDS", 2)
    start = monotonic()
    with pytest.raises(ValueError):
        pages.render(pdf(b"0 0 600 800 re f\n" * 100_000))
    assert monotonic() - start < 10
    # The next claim gets a fresh process.
    monkeypatch.setattr(pages, "PDF_SECONDS", 60)
    assert len(pages.render(good)) == 1


def test_a_killed_service_takes_its_drawing_process_with_it():
    program = """
import os, sys
from app import pages
if __name__ == "__main__":
    try:
        pages.render(sys.stdin.buffer.read())
    finally:
        print(*pages.painter._processes, flush=True)
        os._exit(1)
"""
    # The child keeps this output open, so the call returns only when both have ended.
    ended = subprocess.run(
        [sys.executable, "-c", program],
        input=pdf(b"0 0 9 9 re f"),
        capture_output=True,
        timeout=30,
    )
    assert ended.returncode == 1 and ended.stdout.strip().isdigit()


@pytest.fixture
def host(monkeypatch):
    """A web server on this machine that answers with the bytes a test gives it."""
    answer = dict(first=b"", drip=b"")

    class Reply(StreamRequestHandler):
        def handle(self):
            self.rfile.readline()
            self.wfile.write(answer["first"])
            for letter in answer["drip"]:
                sleep(0.2)
                self.wfile.write(bytes([letter]))

        def finish(self):
            with suppress(OSError):
                super().finish()

    server = ThreadingTCPServer(("127.0.0.1", 0), Reply)
    server.daemon_threads, server.block_on_close = True, False
    server.handle_error = lambda *_: None
    Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setattr(config, "LOCAL_FIXTURES", address)
    yield address, answer
    server.shutdown()


def test_a_server_that_never_ends_its_headers_is_cut_off(host, monkeypatch):
    address, answer = host
    monkeypatch.setattr(files, "MAX_SECONDS", 1)
    answer.update(first=b"HTTP/1.1 200 OK\r\nX-Pad: ", drip=b"a" * 60)
    start = monotonic()
    with pytest.raises(ValueError, match="Download limit"):
        files.fetch(address + "/bill.pdf")
    assert monotonic() - start < 5


def test_a_redirect_to_nowhere_is_a_refused_file_not_a_crash(host):
    address, answer = host
    answer.update(first=b"HTTP/1.1 304 Not Modified\r\n\r\n")
    with pytest.raises(httpx.HTTPStatusError):
        files.fetch(address + "/bill.pdf")


def test_a_claim_that_hangs_ends_the_process_so_docker_can_restart_it():
    program = """
import time
from app import worker
from app.database import create_tables
from app.jobs import enqueue
create_tables()
enqueue("HANGS", "P", True, ["https://example.org/a"])
worker.STUCK_SECONDS = 1
worker.process_job = lambda job: time.sleep(30)
worker.run_one_job()
"""
    ended = subprocess.run([sys.executable, "-c", program], timeout=20, capture_output=True)
    assert ended.returncode == 1 and b"Timeout" in ended.stderr
    create_tables()
    with SessionFactory.begin() as session:
        (job,) = session.query(EvalJob).filter_by(claim_id="HANGS")
        assert job.status == "processing"
    worker.recover()
    with SessionFactory.begin() as session:
        (job,) = session.query(EvalJob).filter_by(claim_id="HANGS")
        assert job.status == "queued"
        session.delete(job)


def test_a_claim_is_not_lost_when_its_outcome_could_not_be_saved(monkeypatch):
    create_tables()
    key = enqueue("DISK-FULL", "P", True, ["https://example.org/a"])
    real, broken = worker.reason, [True]

    def full(error):
        if broken:
            broken.clear()
            raise OperationalError("UPDATE", {}, Exception("disk is full"))
        return real(error)

    def unreadable(job):
        raise ValueError("No readable page")

    monkeypatch.setattr(worker, "reason", full)
    monkeypatch.setattr(worker, "process_job", unreadable)
    stop = Event()
    loop = Thread(target=worker.worker_loop, args=(stop,), daemon=True)
    loop.start()
    for _ in range(100):
        sleep(0.05)
        with SessionFactory() as session:
            status = session.get(EvalJob, key).status
        if status == "failed":
            break
    stop.set()
    loop.join()
    assert status == "failed"


@pytest.fixture
def maintenance(monkeypatch):
    """A core that logs in, then answers every call with a web page."""
    for name in ("SOAP_USER", "SOAP_PASSWORD"):
        monkeypatch.setenv(name, "test")
    replies = dict(Login="<SessionToken>1</SessionToken>")

    def soap(request):
        page = "<html><body>Back soon</body></html>"
        return httpx.Response(200, text=replies.get(request.headers["SOAPAction"], page))

    return Core(httpx.Client(transport=httpx.MockTransport(soap))), replies


def test_a_maintenance_page_is_a_fault_not_an_answer(maintenance):
    core, replies = maintenance
    action = dict(decision="approve", amount=5, request_id="one")
    with pytest.raises(CoreFault, match="SOAP_FAULT"):
        core.push("C", action)
    # Not POLICY_MISMATCH, which would be kept as the core's final answer.
    with pytest.raises(CoreFault, match="SOAP_FAULT"):
        core.policy("P")
    core.token = None
    for page in ("<html/>", "<!DOCTYPE a [<!ENTITY b 'c'>]><a>&b;</a>"):
        replies["Login"] = page
        with pytest.raises(CoreFault, match="SOAP_FAULT"):
            core.policy("P")


def test_a_model_reply_of_any_shape_never_stops_the_claim(monkeypatch):
    doc = dict(kind="bill", page=0, rows=[], observations={}, lines=[], issues=[])
    parts = [dict(message=dict(content=[dict(type="text", text="{}")]))]
    for reply in ([], dict(usage=[1], choices=[]), dict(choices=parts)):
        answer = httpx.Response(200, json=reply, request=httpx.Request("POST", "http://m"))
        monkeypatch.setattr(clauses, "send", lambda *args: answer)
        assert vision.read_again([doc], [b"page"]) == 0


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(config, "SOAP_WRITES", True)
    create_tables()
    with SessionFactory.begin() as session:
        session.query(EvalJob).delete()
    # Without "with", the background worker stays off and nothing is really sent.
    yield TestClient(app, follow_redirects=False)
    with SessionFactory.begin() as session:
        session.query(EvalJob).delete()


def reviewed(claim_id, decision="partial", **values):
    """A claim that an officer has decided, straight into the database."""
    key = new_job_id()
    result = dict(decision="partial", payable_amount=1, fraud_flags=[])
    result["fields"] = dict(patient_name="Asha Example", diagnosis="Fever")
    action = dict(decision=decision, amount=1, request_id=key)
    row = dict(policy_number="P", file_urls=[], channel="desk", status="ready")
    row |= dict(id=key, fingerprint=key, claim_id=claim_id, result=result, action=action)
    with SessionFactory.begin() as session:
        session.add(EvalJob(**row | values))
    return key


def test_one_claim_uploaded_twice_is_decided_once_in_the_core(client):
    asked, first, second = (
        reviewed("SAME", decision) for decision in ("query", "partial", "approve")
    )
    # The hospital's answer to a query comes as a new upload, so that one may follow.
    codes = [client.post(f"/review/{k}/sync").status_code for k in (asked, first, second)]
    assert codes == [303, 303, 409]


def test_simultaneous_clicks_cannot_pass_the_write_limit(client, monkeypatch):
    monkeypatch.setattr(config, "SOAP_WRITE_LIMIT", 2)
    keys = [reviewed(f"LIMIT-{n}") for n in range(8)]
    with ThreadPoolExecutor(8) as pool:
        replies = pool.map(lambda key: client.post(f"/review/{key}/sync"), keys)
    assert sorted(r.status_code for r in replies) == [303] * 2 + [409] * 6


def test_the_public_api_never_shows_an_officers_upload(client):
    assert client.get(f"/api/eval/claims/{reviewed('PRIVATE')}").status_code == 404
    public = reviewed("PUBLIC", channel="eval")
    assert client.get(f"/api/eval/claims/{public}").status_code == 200


def test_a_huge_request_is_refused_before_it_is_read(client):
    claim = dict(claim_id="A", policy_number="P", files=["https://e.org/" + "a" * 2**20])
    assert client.post("/api/eval/claims", json=claim).status_code == 413
    file = [("files", ("a.pdf", b"x" * (files.MAX_BATCH + 2**21)))]
    assert client.post("/upload", files=file).status_code == 413


def test_a_database_error_never_prints_a_signed_link():
    with pytest.raises(OperationalError) as caught, SessionFactory() as session:
        session.execute(text("SELECT :link FROM missing"), dict(link="Signature=SECRET"))
    assert "SECRET" not in str(caught.value)


def test_password_guessing_stops_without_locking_out_the_real_officer(monkeypatch):
    monkeypatch.setattr(config, "OFFICERS", {"asha": "right"})
    monkeypatch.setattr(desk, "WRONG_LOGINS", {})
    create_tables()
    visitor = TestClient(app)

    def login(password, address):
        # A visitor can invent the first part. Only the last one comes from our own proxy.
        header = {"x-forwarded-for": f"{len(desk.WRONG_LOGINS)}.0.0.1, {address}"}
        return visitor.get("/", auth=("asha", password), headers=header).status_code

    assert [login("guess", "203.0.113.5") for _ in range(12)] == [401] * 10 + [429] * 2
    assert login("right", "203.0.113.5") == 429
    assert login("right", "198.51.100.7") == 200
    # A new address in the same IPv6 network is the same visitor.
    codes = [login("guess", f"2001:db8:1:2::{n}") for n in range(11)]
    assert codes == [401] * 10 + [429]
    now = desk.monotonic()
    monkeypatch.setattr(desk, "monotonic", lambda: now + desk.WRONG_SECONDS + 1)
    assert login("right", "203.0.113.5") == 200


def finished(claim_id, invoice, monkeypatch, member=True, flags=(), job=None):
    """Run one claim through the worker with a ready-made reading of its papers."""

    def analyze(blobs, lookup, prior, save_image, progress, **_):
        copied = ["duplicate_bill"] if invoice in prior else []
        result = dict(decision="approve", payable_amount=100, fraud_flags=[*flags, *copied])
        result["fields"] = dict(patient_name="Asha", diagnosis="Fever", total_billed=100)
        trace = dict(times=dict(ingest=0), lines=[], interpretation=dict(state="off"))
        trace |= dict(notes=[], needed=[], member={} if member else None)
        return result, trace, [invoice]

    monkeypatch.setattr(worker, "analyze", analyze)
    key = job or enqueue(claim_id, "P", True, [f"https://example.org/{claim_id}"])
    with SessionFactory() as session:
        worker.process_job(session.get(EvalJob, key))
    return key


def answer(key):
    with SessionFactory() as session:
        result = session.get(EvalJob, key).result
        return result["decision"], result["fraud_flags"]


def test_the_claim_received_later_is_the_copy_even_when_it_is_read_first(client, monkeypatch):
    waiting = enqueue("FIRST", "P", True, ["https://example.org/FIRST"])
    later = finished("SECOND", "inv1", monkeypatch)
    assert answer(later) == ("approve", [])
    finished("FIRST", "inv1", monkeypatch, job=waiting)
    assert answer(waiting) == ("approve", [])
    assert answer(later) == ("query", ["duplicate_bill"])
    # The first claim sent again, and then its copy sent again, change nothing.
    assert answer(finished("FIRST", "inv1", monkeypatch)) == ("approve", [])


def test_a_strangers_claim_cannot_take_a_patients_invoice(client, monkeypatch):
    finished("UNKNOWN-POLICY", "inv2", monkeypatch, member=False)
    finished("OTHER-PERSON", "inv2", monkeypatch, flags=["name_age_mismatch"])
    assert answer(finished("PATIENT", "inv2", monkeypatch)) == ("approve", [])
    copy = finished("REAL-COPY", "inv2", monkeypatch)
    assert answer(copy)[1] == ["duplicate_bill"]


def pay(client, key):
    form = dict(decision="approve", amount=100, reason="Checked the papers")
    assert client.post(f"/review/{key}/action", data=form).status_code == 303


def test_a_claim_read_after_its_copy_was_paid_is_flagged(client, monkeypatch):
    waiting = enqueue("FIRST", "P", True, ["https://example.org/FIRST"])
    pay(client, finished("SECOND", "inv3", monkeypatch))
    finished("FIRST", "inv3", monkeypatch, job=waiting)
    assert answer(waiting)[1] == ["duplicate_bill"]


def test_paying_a_claim_flags_every_undecided_copy(client, monkeypatch):
    # Papers with a wrong name do not own their invoice, until an officer accepts them.
    doubted = finished("A", "inv4", monkeypatch, flags=["name_age_mismatch"])
    ready = finished("B", "inv4", monkeypatch)
    assert answer(ready) == ("approve", [])
    pay(client, doubted)
    assert answer(ready) == ("query", ["duplicate_bill"])
    assert answer(finished("C", "inv4", monkeypatch))[1] == ["duplicate_bill"]
