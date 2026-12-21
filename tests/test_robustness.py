"""Each test pins a defect found on 22 Dec by attacking our own baseline."""

import io

import cv2
import httpx
import numpy as np
import pymupdf
import pytest
from PIL import Image

from app import files, worker
from app.database import SessionFactory, create_tables
from app.extract import amounts, combine, mismatch, parse, vote
from app.jobs import enqueue
from app.models import EvalJob
from app.pages import read_page, render
from app.pipeline import analyze
from tests.test_rules import BILL, MEMBER, SUMMARY, decide, documents


def photo(text):
    """A printed page as a grayscale array, the same shape the renderer yields."""
    with pymupdf.open() as doc:
        doc.new_page().insert_text((60, 70), text, fontsize=16, lineheight=1.65)
        return next(iter(render(doc.tobytes())))


def test_misread_age_never_accuses_a_patient():
    # OCR turned "31 / F" into these. Only a clean number may count as evidence.
    for misread in ("Age / Sex: 3L/F", "Age / Sex: 617 F", "Age / Sex: $2. /F"):
        bill = BILL.replace("Age: 61", misread)
        assert decide(bill).fraud_flags == []


def test_real_age_conflicts_are_flagged():
    other = SUMMARY.replace("Age: 61", "Age: 47")
    assert decide(summary=other).fraud_flags == ["name_age_mismatch"]
    # Documents that agree with each other can still contradict the core record.
    both = decide(BILL.replace("Age: 61", "Age: 47"), other)
    assert both.fraud_flags == ["name_age_mismatch"]


def test_shadow_and_rotation_still_read():
    page = photo(BILL)
    shadow = (page * np.linspace(0.45, 1, page.shape[1])[None, :]).astype("uint8")
    for image in (shadow, cv2.rotate(page, cv2.ROTATE_180), np.rot90(page).copy()):
        doc = parse(read_page(image)[0], 0)
        assert doc["kind"] == "bill"
        assert sum(line["amount"] for line in doc["lines"]) == 29500


def test_stray_decimal_is_not_a_forged_total():
    noisy, forged = documents(
        BILL.replace("29,500.00", "29,500.06"), BILL.replace("29,500.00", "39,500.00")
    )
    assert not mismatch(noisy)
    assert mismatch(forged)


def test_small_exclusions_approve_and_large_ones_do_not():
    plain = BILL.replace("Single @ Rs 10,000", "ICU @ Rs 10,000")
    member = dict(DateOfBirth="1970-06-15")
    ages = lambda text: text.replace("Age: 61", "Age: 56")
    small = decide(ages(plain), ages(SUMMARY), **member)
    assert (small.decision, small.payable_amount) == ("approve", 29000)
    large = ages(plain).replace("Gloves 500.00", "Gloves 5,000.00")
    large = large.replace("29,500", "34,000")
    assert decide(large, ages(SUMMARY), **member).decision == "partial"


def test_impossible_discharge_uses_billed_days_and_keeps_the_flag():
    bad = [text.replace("2026-06-17", "2026-06-13") for text in (BILL, SUMMARY)]
    data = combine(documents(*bad), MEMBER, {})
    assert data["fields"]["discharge_date"] == "2026-06-17"
    assert data["flags"] == ["impossible_dates"]
    assert "2026-06-13" in data["notes"][0]


def test_bare_bill_numbers_are_scoped_to_the_hospital():
    first, second = (
        documents(f"{name}\n" + BILL.replace("Z9", "1042"), SUMMARY)
        for name in ("Lake Hospital", "Hill Hospital")
    )
    owned = dict.fromkeys(combine(first, MEMBER, {})["bill_keys"], "EARLIER")
    assert "duplicate_bill" in combine(first, MEMBER, owned)["flags"]
    assert "duplicate_bill" not in combine(second, MEMBER, owned)["flags"]


def test_one_corrupt_file_keeps_the_claim_alive():
    good = io.BytesIO()
    Image.fromarray(photo(BILL)).save(good, "PNG")
    result, trace, _ = analyze(
        [b"not a document", good.getvalue()], lambda: MEMBER, {}, lambda i, data: None
    )
    assert result["decision"] == "query"
    assert "File 1 could not be read" in trace["issues"]
    assert result["fields"]["total_billed"] == 29500


def test_failed_request_runs_again_and_ready_one_is_reused():
    create_tables()
    request = ("RETRY-9", "P", True, ["https://example.org/z"])
    key = enqueue(*request)
    with SessionFactory.begin() as session:
        job = session.get(EvalJob, key)
        job.status, job.attempts, job.file_urls = "failed", 3, []
    assert enqueue(*request) == key
    with SessionFactory.begin() as session:
        job = session.get(EvalJob, key)
        assert (job.status, job.attempts) == ("queued", 0)
        assert job.file_urls == request[3]
        job.status = "ready"
    assert enqueue(*request) == key
    with SessionFactory() as session:
        assert session.get(EvalJob, key).status == "ready"


def test_new_engine_does_not_replay_an_old_answer(monkeypatch):
    create_tables()
    request = ("ENGINE-1", "P", True, ["https://example.org/e"])
    key = enqueue(*request)
    monkeypatch.setattr("app.jobs.ENGINE", "next-release")
    replacement = enqueue(*request)
    assert replacement != key
    with SessionFactory.begin() as session:
        for job in (key, replacement):
            session.get(EvalJob, job).status = "failed"


def test_first_claim_owns_an_invoice(monkeypatch):
    """Resubmitting the original claim is safe. A later claim with its bill is not."""
    create_tables()
    seen = {}

    def analyze_stub(blobs, lookup, prior, save_image, progress):
        seen.update({k: v for k, v in prior.items() if k == "k"})
        fields = dict(patient_name="Example", total_billed=0)
        result = dict(decision="query", payable_amount=0, fields=fields)
        state = dict(state="off")
        return result, dict(times=dict(ingest=0), lines=[], interpretation=state), ["k"]

    monkeypatch.setattr(worker, "analyze", analyze_stub)
    for claim, url, owner in (("A", "1", {}), ("B", "2", {"k": "A"}), ("A", "3", {})):
        key = enqueue(f"OWN-{claim}", "P", True, [f"https://example.org/{url}"])
        seen.clear()
        worker.process_job(worker.claim_next_job())
        assert {k: v.removeprefix("OWN-") for k, v in seen.items()} == owner
        with SessionFactory() as session:
            assert session.get(EvalJob, key).status == "ready"


def test_redirects_are_followed_but_rechecked(monkeypatch):
    def respond(request):
        if request.url.path == "/start":
            return httpx.Response(302, headers={"location": "/end"})
        if request.url.path == "/trap":
            return httpx.Response(302, headers={"location": "https://127.0.0.1/"})
        return httpx.Response(200, stream=httpx.ByteStream(b"page"))

    real = httpx.Client
    monkeypatch.setattr(
        files.httpx, "Client", lambda **k: real(transport=httpx.MockTransport(respond))
    )
    public = [(0, 0, 0, "", ("93.184.215.14", 443))]
    monkeypatch.setattr(
        files.socket,
        "getaddrinfo",
        lambda host, *a, **k: (
            [(0, 0, 0, "", (host, 443))] if host[0].isdigit() else public
        ),
    )
    assert files.download("https://example.org/start") == b"page"
    with pytest.raises(ValueError):
        files.download("https://example.org/trap")


# The tests below pin faults that a sealed exam found, written by an author who never saw
# this code. It scored 16 of 40 on the first try.

SENTENCES = """City Hospital
Discharge Summary
Example Person, aged 61 years (Male), registration number IP123,
was admitted on 15 Jun 2026 and discharged on 17 Jun 2026
Final diagnosis Pneumonia"""


def test_dates_and_name_inside_a_sentence():
    found = documents(SENTENCES)[0]["observations"]
    assert {field: item["value"] for field, item in found.items()} == {
        "patient_name": "Example Person",
        "age": "61",
        "admission_date": "2026-06-15",
        "discharge_date": "2026-06-17",
        "diagnosis": "Pneumonia",
    }


def test_sections_with_subtotals_and_slash_dash_amounts():
    bill = documents(
        """Statement of Hospital Charges
Bill Ref Z9
Room & Nursing
Bed charges - Single, 2 days at Rs 5,000/- per day Rs 10,000/-
Nursing care (2 days) Rs 2,280/-
Sub-total Rs 12,280/-
X-ray Rs 720/-
Total amount of this bill Rs 13,000/-"""
    )[0]
    assert [line["amount"] for line in bill["lines"]] == [10000, 2280, 720]
    assert (bill["room"]["rate"], bill["room"]["days"]) == (5000, 2)
    assert not mismatch(bill) and not bill["issues"]


def test_boxed_form_and_dot_leaders():
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        boxes = [("Patient", "Example Person"), ("Bill Number", "Z-90")]
        boxes += [("Admission", "15-Jun-2026"), ("Discharge", "17-Jun-2026")]
        page.insert_text((60, 60), "Hospital Bill", fontsize=14)
        for index, (label, value) in enumerate(boxes):
            left, top = 60 + 230 * (index % 2), 80 + 40 * (index // 2)
            page.draw_rect((left, top, left + 230, top + 40), color=(0.6, 0.6, 0.6))
            page.insert_text((left + 6, top + 14), label, fontsize=9)
            page.insert_text((left + 6, top + 32), value, fontsize=12)
        rows = [("Ward charges", "9,000.00"), ("Pharmacy", "850.00")]
        for index, (label, amount) in enumerate(rows + [("Total Bill", "9,850.00")]):
            top = 200 + 28 * index
            page.insert_text((60, top), label + " " + "." * 60, fontsize=12)
            page.insert_text((400, top), amount, fontsize=12)
        image = next(iter(render(pdf.tobytes())))
    doc = parse(read_page(image)[0], 0)
    found = {field: item["value"] for field, item in doc["observations"].items()}
    assert found["patient_name"] == "Example Person"
    assert found["bill_number"] == "Z-90"
    assert found["admission_date"] == "2026-06-15"
    assert found["discharge_date"] == "2026-06-17"
    assert [line["amount"] for line in doc["lines"]] == [9000, 850]
    assert not mismatch(doc)


def test_misread_digit_loses_the_vote():
    bill = documents(BILL.replace("Pharmacy 5,000", "Pharmacy 5,900"))[0]
    right = [20000.0, 4000.0, 5000.0, 500.0, 29500.0]
    vote(bill, [amounts(bill), right, right])
    assert not mismatch(bill)
    # A forged total is printed on the page, so every reading repeats it.
    forged = documents(BILL.replace("29,500", "39,500"))[0]
    vote(forged, [amounts(forged)] * 3)
    assert mismatch(forged)


def test_second_sheet_joins_when_its_number_is_smudged():
    first = "Sheet 1 of 2\n" + BILL.replace("\nTOTAL 29,500.00", "")
    second = "FINAL BILL\nSheet 2 of 2\nBill No: ??\nECG 700.00\nTOTAL 30,200.00"
    data = combine(documents(first, second, SUMMARY), MEMBER, {})
    assert data["flags"] == [] and data["issues"] == []
    assert data["fields"]["total_billed"] == 30200


def test_waiting_period_denies_only_what_is_treated_now():
    early = dict(FirstPolicyStartDate="2025-06-15")
    smudged = SUMMARY + "\nFroceaure: Total knee arthroplasty"
    assert decide(summary=smudged, **early).decision == "reject"
    past = SUMMARY + "\nPast history: cataract surgery in 2019"
    assert decide(summary=past, **early).decision == "partial"
    unclear = SUMMARY + "\nCataract surgery done under local anaesthesia"
    assert decide(summary=unclear, **early).decision == "query"
    assert decide(summary=unclear).decision == "partial"


def test_unreadable_date_is_not_an_impossible_date():
    for misread in ("15/Jnu/2026", "1 15/06/2026", "88/06/2026"):
        bill = BILL.replace("Admitted: 2026-06-15", f"Admitted: {misread}")
        assert decide(bill).fraud_flags == []
    assert decide(BILL.replace("2026-06-15", "31/02/2026")).fraud_flags == [
        "impossible_dates"
    ]
    short = BILL.replace("2026-06-15", "15-06-26").replace("2026-06-17", "17/06/26")
    assert decide(short).payable_amount == decide().payable_amount


def test_paise_column_and_critical_care():
    bill = documents(
        """FINAL BILL
No. PARTICULARS
1 Critical care unit rent (2 days) 40,000 00
2 Urine culture 230 ee
Grand Total Rs. 40,230 00"""
    )[0]
    assert [line["amount"] for line in bill["lines"]] == [40000, 230]
    assert bill["room"]["icu"] and not mismatch(bill)


def test_accident_wording():
    first_month = dict(FirstPolicyStartDate="2026-06-01")
    fell = SUMMARY + "\nSlipped and fell on the stairs at home."
    assert decide(summary=fell, **first_month).decision == "partial"
    kidney = SUMMARY.replace("Pneumonia", "Acute kidney injury")
    assert decide(summary=kidney, **first_month).decision == "reject"
