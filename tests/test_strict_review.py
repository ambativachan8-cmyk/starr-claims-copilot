"""Each test pins a defect that an outside review reproduced on 23 Dec."""

import io
import subprocess
import sys
from contextlib import suppress
from socketserver import StreamRequestHandler, ThreadingTCPServer
from threading import Event, Thread
from time import monotonic, sleep

import httpx
import numpy as np
import pymupdf
import pytest
from PIL import Image
from sqlalchemy.exc import OperationalError

from app import clauses, config, files, pages, vision, worker
from app.core import Core, CoreFault
from app.database import SessionFactory, create_tables
from app.jobs import enqueue
from app.models import EvalJob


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
