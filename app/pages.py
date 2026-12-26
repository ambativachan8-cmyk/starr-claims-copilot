"""Local-only page rendering and OCR. Boxes refer to the displayed, deskewed image."""

import csv
import io
import os
import re
import shutil
import subprocess
import threading
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from multiprocessing import parent_process

import cv2
import numpy as np
import pymupdf
from PIL import Image, ImageOps

cv2.setNumThreads(1)
TESSERACT = (
    os.getenv("TESSERACT")
    or shutil.which("tesseract")
    or r"C:\Program Files\Tesseract-OCR\tesseract.exe"
)

MAX_PIXELS = 25_000_000


# MuPDF cannot be interrupted, and while it draws, no other thread of this service can run.
# A 700-byte file can keep it busy for hours. So it draws in a second process, which stays
# open between claims and can be stopped.
PDF_SECONDS = 60
painter = None


def render(data):
    """Every page of a file, as a gray picture at reading size."""
    # Some hospital systems put a blank line or a byte mark before the PDF header.
    if b"%PDF-" not in data[:1024]:
        return photo_pages(data)
    global painter
    painter = painter or ProcessPoolExecutor(1, initializer=end_with_service)
    try:
        return painter.submit(pdf_pages, data).result(PDF_SECONDS)
    except (TimeoutError, BrokenProcessPool):
        painter.kill_workers()
        painter = None
        raise ValueError("unreadable document") from None


def end_with_service():
    """If the service is killed, its drawing process must not stay behind."""

    def watch():
        parent_process().join()
        os._exit(0)

    threading.Thread(target=watch, daemon=True).start()


def pdf_pages(data):
    pictures = []
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        if doc.needs_pass or not 1 <= len(doc) <= 50:
            raise ValueError("unreadable document")
        for page in doc:
            scale = min(1450 / max(page.rect.width, 1), 2200 / max(page.rect.height, 1))
            pix = page.get_pixmap(
                matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY
            )
            samples = np.frombuffer(pix.samples, dtype=np.uint8)
            pictures.append(samples.reshape(pix.height, pix.width))
    return pictures


def photo_pages(data):
    with Image.open(
        io.BytesIO(data), formats=["JPEG", "PNG", "WEBP", "TIFF"]
    ) as photo:
        # A scanner puts one page in each TIFF frame. A second frame in a phone photo is
        # only a brightness map or a thumbnail, so there the first frame is the page.
        frames = photo.n_frames if photo.format == "TIFF" else 1
        if frames > 50:
            raise ValueError("too many pages")
        for frame in range(frames):
            photo.seek(frame)
            yield shrink(photo)


def shrink(photo):
    """One photographed page at reading size."""
    if photo.width * photo.height > MAX_PIXELS:
        # Phones take 50 megapixels. A JPEG can be opened at a half or a quarter of its size,
        # so the full picture never fills the memory. Other formats have no such short cut.
        photo.draft("L", (1450, 2200))
    if photo.width * photo.height > MAX_PIXELS:
        raise ValueError("oversized image")
    page = ImageOps.exif_transpose(photo).convert("L")
    scale = min(1450 / page.width, 2200 / page.height)
    return np.array(page.resize((int(page.width * scale), int(page.height * scale))))


def flip_dark_panels(gray):
    """Some hospitals print the patient's details white on a dark side panel. Make it dark on
    light like the rest. A shadow or a table top is left alone: it holds no light letters."""
    small = cv2.resize(gray, None, fx=1 / 8, fy=1 / 8, interpolation=cv2.INTER_AREA)
    # The median removes the letters and keeps the surface they are printed on.
    surface = cv2.medianBlur(small, 9)
    _, dark = cv2.threshold(surface, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    dark = cv2.morphologyEx(dark, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    size = (gray.shape[1], gray.shape[0])
    surface = cv2.resize(cv2.medianBlur(small, 21), size).astype(np.int16)
    flipped = gray.copy()
    count, labels, stats, _ = cv2.connectedComponentsWithStats(dark)
    for index in range(1, count):
        if stats[index, cv2.CC_STAT_HEIGHT] < small.shape[0] / 4:
            continue  # Table headings are handled by flip_dark_bands.
        shape = np.where(labels == index, 255, 0).astype(np.uint8)
        panel = cv2.resize(shape, size) > 127
        inner = cv2.erode(panel.astype(np.uint8), np.ones((41, 41), np.uint8)) > 0
        ink = gray[inner].astype(np.int16) - surface[inner]
        light, black = (ink > 45).sum(), (ink < -45).sum()
        # A fifth of the page at least, or an ID card on a dark table would qualify.
        large = inner.sum() > gray.size / 5
        if large and light > 0.003 * inner.sum() and light > 2 * black:
            flipped[panel] = 255 - gray[panel]
    return flipped


def even_light(gray):
    """Divide by the estimated blank paper so a shadow does not read as ink."""
    # Median first, otherwise speckle makes the paper look brighter than it is.
    paper = cv2.dilate(cv2.medianBlur(gray, 5), np.ones((15, 15), np.uint8))
    paper = cv2.medianBlur(paper, 31)
    # A printed black band is not a shadow. Compare with the paper of the wider area, or
    # its white lettering is lost. The wider view is taken small because it is slow.
    wide = cv2.resize(paper, None, fx=1 / 8, fy=1 / 8, interpolation=cv2.INTER_AREA)
    wide = cv2.medianBlur(wide, 41)
    wide = cv2.resize(wide, (gray.shape[1], gray.shape[0]))
    paper = np.maximum(paper, (wide * 0.5).astype(np.uint8))
    return cv2.divide(cv2.GaussianBlur(gray, (3, 3), 0), paper, scale=255)


def straighten(gray):
    height, width = gray.shape
    mask = cv2.threshold(gray, 140, 255, cv2.THRESH_BINARY_INV)[1]
    # Join words into rows, then take a robust baseline across rows.
    joined = cv2.dilate(mask, np.ones((3, 32), np.uint8))
    angles = []
    for contour in cv2.findContours(joined, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]:
        _, (w, h), angle = cv2.minAreaRect(contour)
        if max(w, h) > 150 and min(w, h) < 65:
            angle = (angle + 45) % 90 - 45
            if abs(angle) < 12:
                angles.append(angle)
    tilt = float(np.median(angles)) if angles else 0
    if abs(tilt) < 0.15:
        return gray
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), tilt, 1)
    return cv2.warpAffine(gray, matrix, (width, height), borderValue=255)


def flip_dark_bands(gray):
    """Table headings and totals are often white on black. OCR expects black on white."""
    dark = cv2.threshold(gray, 110, 255, cv2.THRESH_BINARY_INV)[1]
    solid = cv2.morphologyEx(dark, cv2.MORPH_CLOSE, np.ones((9, 25), np.uint8))
    band = cv2.morphologyEx(solid, cv2.MORPH_OPEN, np.ones((24, 160), np.uint8))
    flipped = gray.copy()
    count, labels = cv2.connectedComponents(band)
    for index in range(1, count):
        inside = labels == index
        # A real band is mostly ink. Dense bold text closes up too, but is mostly paper.
        if (gray[inside] < 110).mean() > 0.55:
            # Stretch the contrast so the inverted grey becomes white paper.
            flipped[inside] = np.clip((255.0 - gray[inside]) * 1.6, 0, 255)
    return flipped


def erase_rules(gray):
    """Remove box borders and dot leaders, which OCR would otherwise read as letters."""
    faint = cv2.threshold(gray, 215, 255, cv2.THRESH_BINARY_INV)[1]
    ink = cv2.threshold(gray, 170, 255, cv2.THRESH_BINARY_INV)[1]
    rules = np.zeros_like(ink)
    # No letter is this long or this tall, so only ruled lines survive the opening.
    for shape in ((1, 90), (55, 1)):
        rules |= cv2.morphologyEx(faint, cv2.MORPH_OPEN, np.ones(shape, np.uint8))
    # A leader is a long run of marks that are each no bigger than a full stop or dash.
    _, labels, stats, _ = cv2.connectedComponentsWithStats(ink)
    small = (stats[:, cv2.CC_STAT_HEIGHT] <= 7) & (stats[:, cv2.CC_STAT_WIDTH] <= 14)
    small[0] = False
    marks = np.where(small[labels], 255, 0).astype(np.uint8)
    runs = cv2.morphologyEx(marks, cv2.MORPH_CLOSE, np.ones((1, 25), np.uint8))
    runs = cv2.morphologyEx(runs, cv2.MORPH_OPEN, np.ones((1, 90), np.uint8))
    rules |= marks & cv2.dilate(runs, np.ones((7, 25), np.uint8))
    clean = gray.copy()
    clean[cv2.dilate(rules, np.ones((3, 3), np.uint8)) > 0] = 255
    return clean


def sharpen(gray):
    """Undo most of the blur of a shaky photo. Without this Tesseract read 85 of 131 expense
    names on blurred bills, and with it all of them. A page that is already sharp gets less."""
    detail = [
        cv2.Laplacian(cv2.GaussianBlur(gray, (0, 0), size), cv2.CV_32F).std() for size in (1, 3)
    ]
    strength = 2 if detail[0] > 3.5 * detail[1] else 4
    return cv2.addWeighted(gray, 1 + strength, cv2.GaussianBlur(gray, (0, 0), 3), -strength, 0)


def cells(words):
    """Split a row at wide gaps. Keep each part's left and right edge to follow columns."""
    parts, end = [], None
    height = sorted(int(w["height"]) for w in words)[len(words) // 2]
    for word in words:
        left = int(word["left"])
        if end is None or left - end > 1.5 * height:
            parts.append([left, word["text"], 0])
        else:
            parts[-1][1] += " " + word["text"]
        end = parts[-1][2] = left + int(word["width"])
    return parts


def real_words(rows):
    """Sideways text still yields fragments, but almost no long confident words."""
    return sum(
        len(re.findall(r"[A-Za-z]{4,}", row["text"]))
        for row in rows
        if row["confidence"] >= 60
    )


def contrast(gray):
    """How much stands out from the paper: 1 or less on a blank page, 3 or more under any blur."""
    small = cv2.resize(gray, (200, 280), interpolation=cv2.INTER_AREA).astype(np.float32)
    return float((small - cv2.GaussianBlur(small, (0, 0), 12))[20:-20, 20:-20].std())


def read_page(gray):
    """The first reader, Tesseract. Return its rows and the upright, straightened picture."""
    gray = even_light(flip_dark_panels(gray))
    upright = best = ocr(gray)
    if real_words(upright[0]) < 8:
        # A photo taken sideways or upside down. Keep whichever turn reads best.
        for turns in (1, 3, 2):
            turned = np.rot90(gray, turns)
            height, width = turned.shape
            scale = min(1450 / width, 2200 / height)
            attempt = ocr(cv2.resize(turned, None, fx=scale, fy=scale))
            best = max(best, attempt, key=lambda read: real_words(read[0]))
    # A page in Hindi reads badly every way up. One lucky word must not turn it over.
    return best if real_words(best[0]) >= 8 else upright


second_reader = None
one_page = threading.Lock()


def read_again(jpeg):
    """The second reader, RapidOCR, on the picture that read_page returned. It finds and reads
    text with neural networks, so it does not share Tesseract's mistakes. Its models come with
    the package and run on this machine."""
    global second_reader
    image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    with one_page:  # One page at a time already uses every processor.
        if second_reader is None:
            from rapidocr import RapidOCR

            second_reader = RapidOCR(
                params={
                    "Global.use_cls": False,
                    "Global.log_level": "error",
                    "EngineConfig.onnxruntime.intra_op_num_threads": min(4, os.cpu_count() or 1),
                    # Finding the text works at a smaller size. It is still read at full size.
                    "Det.limit_type": "max",
                    "Det.limit_side_len": 960,
                    "Rec.rec_batch_num": 1,
                }
            )
        found = second_reader(image)
    if found.boxes is None:
        return []
    words = [
        dict(
            # It often drops the space between two words, as in "Geeta MenonCollected".
            text=re.sub(r"(?<=[a-z])(?=[A-Z][a-z])", " ", text),
            conf=100 * float(score),
            left=int(box[:, 0].min()),
            top=int(box[:, 1].min()),
            width=int(np.ptp(box[:, 0])),
            height=int(np.ptp(box[:, 1])),
        )
        for box, text, score in zip(found.boxes, found.txts, found.scores)
    ]
    lines = []
    for word in sorted(words, key=lambda word: word["top"] + word["height"] / 2):
        middle = word["top"] + word["height"] / 2
        last = lines[-1][-1] if lines else None
        if last and last["top"] < middle < last["top"] + last["height"]:
            lines[-1].append(word)
        else:
            lines.append([word])
    return [row_of(sorted(line, key=lambda word: word["left"])) for line in lines]


def row_of(words):
    """One printed row, from the words either reader found on it."""
    top = min(int(w["top"]) for w in words)
    bottom = max(int(w["top"]) + int(w["height"]) for w in words)
    return dict(
        text=" ".join(w["text"] for w in words),
        y=top,
        h=bottom - top,
        cells=cells(words),
        confidence=round(sum(float(w["conf"]) for w in words) / len(words)),
        sure=[(w["text"], round(float(w["conf"]))) for w in words],
    )


def ocr(gray):
    image = straighten(gray)
    clean = sharpen(erase_rules(flip_dark_bands(image)))
    result = subprocess.run(
        [TESSERACT, "stdin", "stdout", "-l", "eng", "--psm", "6", "tsv"],
        input=cv2.imencode(".png", clean)[1].tobytes(),
        capture_output=True,
        timeout=90,
        check=True,
        env={**os.environ, "OMP_THREAD_LIMIT": "1"},
    )
    groups = defaultdict(list)
    for word in csv.DictReader(
        result.stdout.decode().splitlines(), delimiter="\t", quoting=csv.QUOTE_NONE
    ):
        if word["text"] and word["text"].strip():
            groups[word["block_num"], word["par_num"], word["line_num"]].append(word)
    rows = [row_of(words) for words in groups.values()]
    return rows, cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 87])[1].tobytes()
