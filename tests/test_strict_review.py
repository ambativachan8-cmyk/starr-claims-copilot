"""Each test pins a defect that an outside review reproduced on 23 Dec."""

import io
from contextlib import suppress
from socketserver import StreamRequestHandler, ThreadingTCPServer
from threading import Thread
from time import monotonic, sleep

import httpx
import numpy as np
import pymupdf
import pytest
from PIL import Image

from app import config, files, pages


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
