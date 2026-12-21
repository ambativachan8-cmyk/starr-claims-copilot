"""Local-only page rendering and OCR. Boxes refer to the displayed, deskewed image."""

import csv
import io
import os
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


def read_page(gray):
    image = straighten(gray)
    result = subprocess.run(
        [TESSERACT, "stdin", "stdout", "-l", "eng", "--psm", "6", "tsv"],
        input=cv2.imencode(".png", image)[1].tobytes(),
        capture_output=True,
        timeout=25,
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
                confidence=round(sum(float(w["conf"]) for w in words) / len(words)),
            )
        )
    return rows, cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 87])[
        1
    ].tobytes()
