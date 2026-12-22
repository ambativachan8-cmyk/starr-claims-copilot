"""Local-only page rendering and OCR. Boxes refer to the displayed, deskewed image."""

import csv
import io
import os
import re
import shutil
import subprocess
from collections import defaultdict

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


def render(data):
    if data.startswith(b"%PDF"):
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass or not 1 <= len(doc) <= 50:
                raise ValueError("unreadable document")
            for page in doc:
                scale = min(
                    1450 / max(page.rect.width, 1), 2200 / max(page.rect.height, 1)
                )
                pix = page.get_pixmap(
                    matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY
                )
                yield np.frombuffer(pix.samples, dtype=np.uint8).reshape(
                    pix.height, pix.width
                )
    else:
        with Image.open(
            io.BytesIO(data), formats=["JPEG", "PNG", "WEBP", "TIFF"]
        ) as photo:
            if (
                photo.width * photo.height > 25_000_000
                or getattr(photo, "n_frames", 1) != 1
            ):
                raise ValueError("oversized or multiple images")
            photo = ImageOps.exif_transpose(photo).convert("L")
            scale = min(1450 / photo.width, 2200 / photo.height)
            yield np.array(
                photo.resize((int(photo.width * scale), int(photo.height * scale)))
            )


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


def read_page(gray, erase=True):
    gray = even_light(gray)
    upright = best = ocr(gray, erase)
    if real_words(upright[0]) < 8:
        # A photo taken sideways or upside down. Keep whichever turn reads best.
        for turns in (1, 3, 2):
            turned = np.rot90(gray, turns)
            height, width = turned.shape
            scale = min(1450 / width, 2200 / height)
            attempt = ocr(cv2.resize(turned, None, fx=scale, fy=scale), erase)
            best = max(best, attempt, key=lambda read: real_words(read[0]))
    # A page in Hindi reads badly every way up. One lucky word must not turn it over.
    return best if real_words(best[0]) >= 8 else upright


def ocr(gray, erase=True):
    image = straighten(gray)
    clean = flip_dark_bands(image)
    if erase:
        clean = erase_rules(clean)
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
    rows = []
    for words in groups.values():
        top = min(int(w["top"]) for w in words)
        bottom = max(int(w["top"]) + int(w["height"]) for w in words)
        rows.append(
            dict(
                text=" ".join(w["text"] for w in words),
                y=top,
                h=bottom - top,
                cells=cells(words),
                confidence=round(sum(float(w["conf"]) for w in words) / len(words)),
            )
        )
    return rows, cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 87])[
        1
    ].tobytes()
