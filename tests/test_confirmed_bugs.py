"""The wrong amounts that the evaluation of 25 December confirmed, and the old headline after a
decision. Every test here failed on the build of that day. The papers are invented."""

import re

import cv2
import numpy as np
import pymupdf
import pytest
from fastapi.testclient import TestClient

from app import config, worker
from app.combine import combine
from app.database import SessionFactory
from app.jobs import enqueue
from app.main import app
from app.models import EvalJob
from app.pipeline import analyze
from app.rules import adjudicate
from scripts.sample_policy import policy
from tests.test_bill_traps import PATIENT
from tests.test_new_rules import BED, outcome, papers
from tests.test_robustness import photo
from tests.test_rules import BILL, MEMBER, SUMMARY, documents
from tests.test_service_round8 import add
from tests.test_short_stay import held


def png(gray):
    return cv2.imencode(".png", gray)[1].tobytes()


@pytest.mark.parametrize(
    "printed, registered",
    [
        ("Sunita Joshi", "Anita Joshi"),
        ("Rohan Menon", "Mohan Menon"),
        ("Mohan Rao", "Mohan Menon"),
    ],
)
def test_a_similar_name_is_another_person(printed, registered):
    docs = documents(*(page.replace("Example Person", printed) for page in (BILL, SUMMARY)))
    member = MEMBER | dict(MemberName=registered)
    assert combine(docs, member, {})["flags"] == ["name_age_mismatch"]


@pytest.mark.parametrize("blur", [8, 14])
def test_a_page_too_blurred_to_read_is_named(monkeypatch, tmp_path, blur):
    monkeypatch.setattr(config, "VISION_ENABLED", False)
    lost = cv2.GaussianBlur(np.ascontiguousarray(photo(BILL.replace("Z9", "K4"))), (0, 0), blur)
    pages = [png(photo(BILL)), png(photo(SUMMARY)), png(lost)]
    result, trace, _ = analyze(pages, lambda: MEMBER, {}, lambda index, jpeg: None)
    assert result["decision"] == "query"
    assert "File 3, page 1 could not be read" in trace["issues"]


@pytest.mark.parametrize(
    "came, left",
    [
        ("15/06/2026 / 2100 hrs", "16/06/2026 / 1800 hrs"),
        ("15/06/2026 9 PM", "16/06/2026 6 PM"),
        ("15-Jun-2026 09:00 PM Mon", "16-Jun-2026 06:00 PM Tue"),
    ],
)
def test_under_24_hours_is_seen_in_every_way_to_print_a_time(came, left):
    result, found = held(came, left)
    assert result["decision"] == "query" and "21:00 to 18:00" in found[0]


@pytest.mark.parametrize(
    "words, head",
    [
        ("Day care: N/A", ""),
        ("Day care: Not applicable", ""),
        ("", "Lotus Day Care Centre\n"),
        ("Review in day care after a week", ""),
    ],
)
def test_the_words_day_care_alone_do_not_lift_the_room_limit(words, head):
    docs = papers("2027-01-05", "2027-01-06", f"Dialysis\n{words}", BED)
    docs[1] = documents(head + "\n".join(row["text"] for row in docs[1]["rows"]))[0] | dict(page=1)
    assert outcome(docs)[2] == "inpatient"


@pytest.fixture
def desk(monkeypatch):
    """Claims go through the real queue and rules. Only the reading of pictures is left out."""
    monkeypatch.setattr(worker.core, "policy", lambda number: dict(PATIENT, PolicyNumber=number))

    def analyze(files, lookup, prior, save_image, progress, **_):
        found = combine(documents(*(data.decode() for data in files)), member := lookup(), prior)
        result, trace = adjudicate(found, member, policy(member["Plan"]))
        trace |= dict(times=dict(ingest=0), docs=[dict(rows=[1])])
        return result, trace, found["bill_keys"]

    monkeypatch.setattr(worker, "analyze", analyze)

    def claim(name, bill, number="P1", read=True):
        summary = SUMMARY.replace("61", "56")
        key = enqueue(name, number, True, [bill.encode(), summary.encode()], channel="desk")
        while read and worker.run_one_job():
            pass
        return key

    return claim


def answer(key):
    with SessionFactory() as session:
        job = session.get(EvalJob, key)
        return job.result["decision"], job.result["fraud_flags"], job.trace["issues"]


OWN = BILL.replace("Age: 61\n", "").replace("10,000/day", "5,000/day").replace("20,000", "10,000")
OWN = OWN.replace("29,500", "19,500")
ASKED = [
    "This stay was already claimed under ONE with another bill number. "
    "Check that nothing is paid twice"
]


def test_the_same_stay_under_a_new_bill_number_is_a_question(desk):
    assert answer(desk("ONE", OWN)) == ("approve", [], [])
    again = desk("TWO", OWN.replace("Z9", "Z77"))
    assert answer(again) == ("query", [], ASKED)
    # The copy of a bill is named as such, and another member or stay asks nothing.
    assert answer(desk("COPY", OWN))[1] == ["duplicate_bill"]
    assert answer(desk("OTHER", OWN.replace("Z9", "Z78"), "P2")) == ("approve", [], [])
    # A claim that comes again is not asked about itself.
    assert answer(desk("ONE", OWN.replace("Z9", "Z99"))) == ("approve", [], [])


def test_the_later_claim_is_asked_even_when_it_was_read_first(desk):
    first = desk("ONE", OWN, read=False)
    with SessionFactory.begin() as session:
        session.get(EvalJob, first).status = "waiting"
    second = desk("TWO", OWN.replace("Z9", "Z77"))
    assert answer(second) == ("approve", [], [])
    with SessionFactory.begin() as session:
        session.get(EvalJob, first).status = "queued"
    while worker.run_one_job():
        pass
    assert answer(first) == ("approve", [], []) and answer(second) == ("query", [], ASKED)


@pytest.mark.parametrize("top", ["DUPLICATE COPY", "TAX INVOICE", "Scanned 12-10-2026"])
def test_a_line_above_the_letterhead_does_not_hide_a_copy(top):
    # "1042" alone means nothing, so the hospital's name goes with it.
    bill = "Lake Hospital\n" + BILL.replace("Z9", "1042")
    first = combine(documents(bill, SUMMARY), MEMBER, {})
    prior = dict.fromkeys(first["bill_keys"], "ONE")
    assert combine(documents(f"{top}\n{bill}", SUMMARY), MEMBER, prior)["flags"] == ["duplicate_bill"]


def test_the_headline_is_the_officers_once_the_decision_is_final():
    client = TestClient(app, base_url="http://127.0.0.1", follow_redirects=False)
    key = add()

    def headline():
        page = client.get(f"/review/{key}").text
        top = page.split('<section class="proposal">')[1].split('class="bar"')[0]
        return re.search(r"<h2>(.*?)</h2>", top)[1], re.search(r'class="tag (\w+)"', top)[1]

    proposed = headline()
    form = dict(decision="query", amount=100, reason="Asked the hospital")
    assert client.post(f"/review/{key}/action", data=form).status_code == 303
    assert headline() == proposed  # An open question is no decision.
    with SessionFactory() as session:
        request = session.get(EvalJob, key).action["request_id"]
    form = dict(decision="partial", amount=9000, reason="Checked the papers", replaces=request)
    assert client.post(f"/review/{key}/action", data=form).status_code == 303
    assert headline() == ("₹9,000", "partial")
    row = client.get("/").text.split(f"/review/{key}")[1].split("</tr>")[0]
    assert "₹9,000" in row and 'class="tag partial"' in row
