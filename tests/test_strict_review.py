"""Each test pins a defect that an outside review reproduced on 23 Dec."""

import io
from time import monotonic

import numpy as np
import pymupdf
import pytest
from PIL import Image

from app import pages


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
