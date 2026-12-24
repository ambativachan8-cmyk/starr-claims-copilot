"""Each test pins a defect found on 22 Dec by attacking our own baseline."""

import copy
import io

import cv2
import httpx
import numpy as np
import pymupdf
import pytest
from PIL import Image

from app import config, files, vision, worker
from app.combine import combine, join_bills
from app.database import SessionFactory, create_tables
from app.extract import mismatch, parse
from app.jobs import enqueue
from app.models import EvalJob
from app.pages import read_page, render
from app.pipeline import analyze, usable
from app.readings import amounts, vote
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


def test_split_bill_number_never_accuses_the_next_patient():
    # OCR put a space inside the number. The first half matches every bill of that hospital.
    def keys(printed):
        bill = BILL.replace("Bill No: Z9", "Bill No: " + printed)
        return combine(documents(bill, SUMMARY), MEMBER, {})["bill_keys"]

    for printed in ("SUN/2026/ 91722", "SUN /2026/91 722", "SUN/2026/91722"):
        assert keys(printed) == ["sun202691722"]
    assert keys("KIMS-IP-88 136") != keys("KIMS-IP-88 124")
    # Half a number is no number. An officer checks it.
    half = combine(
        documents(BILL.replace("Z9", "SUN/2026/"), SUMMARY),
        MEMBER,
        {"sun2026": "OTHER"},
    )
    assert half["flags"] == [] and "Verify bill number" in half["issues"]


def test_one_corrupt_file_keeps_the_claim_alive():
    good = io.BytesIO()
    Image.fromarray(photo(BILL)).save(good, "PNG")
    result, trace, _ = analyze(
        [b"not a document", good.getvalue()], lambda: MEMBER, {}, lambda i, data: None
    )
    assert result["decision"] == "query"
    assert "File 1 could not be read" in trace["issues"]
    assert result["fields"]["total_billed"] == 29500


def test_officer_is_told_when_the_second_reading_fails(monkeypatch):
    def silent(jpeg, by_hand):
        raise httpx.ReadTimeout("No answer")

    monkeypatch.setattr(vision, "look", silent)
    monkeypatch.setattr(config, "VISION_ENABLED", True)
    page = cv2.imencode(".png", photo(SUMMARY))[1].tobytes()
    _, trace, _ = analyze([page], lambda: MEMBER, {}, lambda index, data: None)
    assert any("no second reading" in note for note in trace["notes"])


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

    def analyze_stub(blobs, lookup, prior, save_image, progress, **_):
        seen.update({k: v for k, v in prior.items() if k == "k"})
        fields = dict(patient_name="Example", total_billed=0)
        result = dict(decision="query", payable_amount=0, fields=fields, fraud_flags=[])
        state = dict(state="off")
        trace = dict(times=dict(ingest=0), lines=[], interpretation=state, member={})
        return result, trace | dict(notes=[], needed=[]), ["k"]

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


def test_table_is_proven_by_its_total():
    """A side panel shares every row with the table, and one row hides its heading."""

    def row(y, *cells):
        text = " ".join(cell[1] for cell in cells)
        return dict(text=text, y=y, h=20, confidence=95, cells=[list(c) for c in cells])

    rows = [
        row(0, (400, "Final Bill", 600)),
        row(40, (40, "Date discharged", 200)),
        row(60, (400, "Ward rent", 560), (900, "4,000.00", 1000)),
        row(80, (40, "26/Nov/2026", 180), (400, "Nursing", 500), (920, "800.00", 1000)),
        row(
            120,
            (40, "58 yrs, Male", 180),
            (400, "Syringes", 500),
            (920, "200.00", 1000),
        ),
        row(
            160,
            (40, "Accommodation", 190),
            (400, "AMOUNT BILLED.", 600),
            (880, "Rs. 5,000.00", 1000),
        ),
    ]
    doc = parse(rows, 0)
    assert [(line["label"], line["amount"]) for line in doc["lines"]] == [
        ("Ward rent", 4000),
        ("Nursing", 800),
        ("Syringes", 200),
    ]
    assert doc["total"]["amount"] == 5000 and not doc["issues"]
    assert doc["observations"]["discharge_date"]["value"] == "2026-11-26"
    # The same table under a forged total must stay a mismatch.
    rows[-1] = row(160, (400, "AMOUNT BILLED", 600), (870, "Rs. 15,000.00", 1000))
    assert mismatch(parse(rows, 0))


def test_total_chooses_between_readings():
    from app.readings import balancing

    reads = [[4000, 258, 4250], [4008, 250, 4250], [4000, 258, 4250]]
    assert balancing(reads) == (4000, 250)
    assert balancing([[4000, 258, 9000], [4008, 250, 9000]]) is None
    # Two mixes fit, so neither is proven.
    assert balancing([[1, 2, 3], [2, 1, 3]]) is None


def test_white_on_black_total_survives_light_correction():
    image = photo(BILL)
    height, width = image.shape
    band = np.full((70, width), 25, np.uint8)
    cv2.putText(band, "AMOUNT BILLED  Rs. 29,500.00", (70, 48), 0, 1.3, 255, 3)
    page = np.vstack([image[: height - 70], band])
    text = " ".join(row["text"] for row in read_page(page)[0])
    assert "BILLED" in text and "29,500" in text


def test_dead_link_and_broken_page_reach_an_officer(monkeypatch):
    good = io.BytesIO()
    Image.fromarray(photo(BILL)).save(good, "PNG")
    create_tables()
    key = enqueue("DEAD-1", "P", True, ["https://a.example/1", "https://a.example/2"])

    def download(url):
        if url.endswith("2"):
            raise httpx.ConnectError("gone")
        return good.getvalue()

    monkeypatch.setattr(worker, "download", download)
    monkeypatch.setattr(worker.core, "policy", lambda number: MEMBER)
    for _ in range(3):
        while (job := worker.claim_next_job()) and job.id != key:
            pass
        try:
            worker.process_job(job)
        except httpx.ConnectError:
            with SessionFactory.begin() as session:
                session.get(EvalJob, key).status = "queued"
    with SessionFactory() as session:
        job = session.get(EvalJob, key)
        assert (job.status, job.attempts) == ("ready", 3)
        assert job.result["decision"] == "query"
        assert "File 2 could not be read" in job.trace["issues"]


def test_an_expired_link_is_final_and_a_busy_host_is_not(monkeypatch):
    monkeypatch.setattr(files.time, "sleep", lambda seconds: None)
    for status, expected in (
        (403, ValueError),
        (404, ValueError),
        (503, httpx.HTTPError),
    ):

        def fetch(url, attempt):
            request = httpx.Request("GET", url)
            httpx.Response(status, request=request).raise_for_status()

        monkeypatch.setattr(files, "fetch", fetch)
        with pytest.raises(expected):
            files.download("https://files.example/1")


def test_each_attempt_uses_the_next_address_of_a_host(monkeypatch):
    found = [(0, 0, 0, "", (ip, 443)) for ip in ("8.8.8.8", "8.8.4.4")]
    monkeypatch.setattr(files.socket, "getaddrinfo", lambda *_, **__: found)
    pinned = [files.target("https://a.example/1", n)[0].host for n in range(3)]
    assert pinned == ["8.8.8.8", "8.8.4.4", "8.8.8.8"]


def test_claim_that_keeps_crashing_the_service_is_stopped():
    create_tables()
    key = enqueue("CRASH-1", "P", True, ["https://a.example/1"])
    with SessionFactory.begin() as session:
        job = session.get(EvalJob, key)
        job.status, job.attempts = "processing", 3
    worker.recover()
    with SessionFactory() as session:
        assert session.get(EvalJob, key).status == "failed"


def test_blurred_copy_of_an_invoice_is_not_a_conflict():
    clear, blurred = documents(BILL, BILL)
    blurred["lines"][0]["amount"] += 8
    for pages in ([clear, blurred], [blurred, clear]):
        bills, issues = join_bills(copy.deepcopy(pages))
        assert not issues and not mismatch(*bills.values())
    # A different printed total is a real conflict, however well each copy adds up.
    blurred["total"]["amount"] += 500
    assert join_bills([clear, blurred])[1]


def test_a_bill_photographed_twice_is_paid_once_even_if_its_number_was_misread():
    def twice(first, second):
        pages = documents(BILL, BILL)
        for page, number in zip(pages, (first, second)):
            page["observations"]["bill_number"] = dict(value=number, row=0, page=0)
        return join_bills(pages)

    # On the live server the second photo of "SMMH/327/IP" read as "SMMH/327/I1P", and
    # the claim was approved for twice its bill.
    for misread in ("SMMH/327/I1P", "5MMH/327/1P"):
        bills, issues = twice("SMMH/327/IP", misread)
        assert len(bills) == 1 and not issues
    # A number that truly differs may be a second bill, so an officer decides.
    bills, issues = twice("SMMH/327/IP", "SMMH/328/IP")
    assert len(bills) == 1 and issues


def test_a_retry_waits_longer_each_time_and_lets_new_claims_go_first(monkeypatch):
    create_tables()
    with SessionFactory.begin() as session:
        session.query(EvalJob).filter_by(status="queued").delete()
    order, waits = [], []
    monkeypatch.setattr(config, "RETRY_WAIT_SECONDS", 5)
    monkeypatch.setattr(worker, "sleep", waits.append)

    def outage(job):
        order.append(job.claim_id)
        raise httpx.ConnectError("The host is still starting")

    monkeypatch.setattr(worker, "process_job", outage)
    enqueue("REBOOT-1", "P", True, ["https://a.example/1"])
    worker.run_one_job()
    enqueue("REBOOT-2", "P", True, ["https://a.example/2"])
    for _ in range(5):
        worker.run_one_job()
    assert order == ["REBOOT-1", "REBOOT-2"] * 3
    assert waits == [0, 0, 5, 5, 10, 10]


def test_new_policy_wording_does_not_replay_an_old_answer(monkeypatch, tmp_path):
    create_tables()
    monkeypatch.setattr("app.config.POLICIES", str(tmp_path))
    request = ("WORDING-1", "P", True, ["https://example.org/w"])
    (tmp_path / "smart_policy_wording.pdf").write_bytes(b"co-payment of 10%")
    key = enqueue(*request)
    assert enqueue(*request) == key
    (tmp_path / "smart_policy_wording.pdf").write_bytes(b"co-payment of 15%")
    replacement = enqueue(*request)
    assert replacement != key
    with SessionFactory.begin() as session:
        for job in (key, replacement):
            session.get(EvalJob, job).status = "failed"


@pytest.mark.parametrize("missing", ["SumInsured", "MemberName", "PolicyNumber", "Plan"])
def test_an_incomplete_core_record_goes_to_an_officer(missing):
    assert usable(MEMBER) == MEMBER
    assert usable({k: v for k, v in MEMBER.items() if k != missing}) is None
    assert usable(MEMBER | {missing: ""}) is None
