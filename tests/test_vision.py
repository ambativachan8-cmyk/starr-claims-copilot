"""What code believes, and refuses to believe, from the second reader."""

import json
from copy import deepcopy

import httpx
import pytest

from app import clauses, config, pipeline, vision
from app.extract import combine
from tests.test_rules import BILL, MEMBER, SUMMARY, documents

LINES = [
    dict(label="Room rent", quantity=2, rate="10,000.00", amount="20,000.00"),
    dict(label="Nursing charges", amount="4,000.00"),
    dict(label="Pharmacy", amount="5,000.00"),
    dict(label="Gloves", amount=500),
]
TRANSCRIPT = dict(kind="bill", bill_number="Z9", lines=LINES, total="29,500.00")


def second(bill, transcript, summary=SUMMARY):
    docs = documents(bill, summary)
    vision.merge(docs[0], deepcopy(transcript))
    return combine(docs, MEMBER, {})


def test_a_layout_ocr_could_not_follow_is_rescued():
    broken = BILL.replace("Pharmacy 5,000.00", "5,000.00\nPharmacy")
    before = combine(documents(broken, SUMMARY), MEMBER, {})
    assert before["issues"] or before["flags"]
    after = second(broken, TRANSCRIPT)
    assert after["flags"] == [] and after["issues"] == []
    assert after["fields"]["total_billed"] == 29500
    # Each amount still points at the printed row, so the officer can check it.
    rows = documents(broken)[0]["rows"]
    assert "5,000.00" in rows[after["lines"][2]["row"]]["text"]


def test_a_forged_total_cannot_be_corrected_by_the_model():
    forged = BILL.replace("29,500", "69,500")
    tidy = second(forged, TRANSCRIPT)  # the model "fixes" the total
    assert tidy["flags"] == ["total_mismatch"]
    padded = [*LINES[:3], dict(label="Gloves", amount=40500)]  # or invents a line
    fudged = second(forged, TRANSCRIPT | dict(lines=padded, total="69,500.00"))
    assert fudged["flags"] == ["total_mismatch"]
    assert fudged["fields"]["total_billed"] == 29500


def test_both_readers_agreeing_on_a_forged_total_is_evidence():
    forged = BILL.replace("29,500", "69,500")
    honest = second(forged, TRANSCRIPT | dict(total="69,500.00"))
    assert honest["flags"] == ["total_mismatch"] and honest["issues"] == []


def test_forgery_is_named_on_a_bill_ocr_could_not_follow():
    forged = BILL.replace("Pharmacy 5,000.00", "5,000.00\nPharmacy")
    forged = forged.replace("29,500", "69,500")
    honest = TRANSCRIPT | dict(total="69,500.00")
    assert second(forged, honest)["flags"] == ["total_mismatch"]
    # A row the model skipped is our failure, not the hospital's.
    skipped = second(forged, honest | dict(lines=[LINES[0], *LINES[2:]]))
    assert skipped["flags"] == [] and skipped["issues"]


def test_a_total_with_a_hindi_label_needs_the_sum_and_an_officer():
    hindi = BILL.replace("TOTAL", "wom Ut").replace("Pharmacy 5,000.00", "gare")
    found = second(hindi, TRANSCRIPT)
    assert found["fields"]["total_billed"] == 29500 and found["issues"]
    # Lines that miss the printed total are not believed.
    wrong = second(hindi, TRANSCRIPT | dict(lines=LINES[1:]))
    assert wrong["fields"]["total_billed"] != 29500 and wrong["issues"]


def test_a_date_from_a_side_panel_is_not_a_skipped_bill_row():
    beside = BILL.replace("Pharmacy 5,000.00", "Date discharged 5\n5,000.00\nPharmacy")
    beside = beside.replace("29,500", "69,500")
    honest = TRANSCRIPT | dict(total="69,500.00")
    found = second(beside, honest)
    assert found["flags"] == ["total_mismatch"]
    assert found["fields"]["total_billed"] == 29500
    # A small amount printed like the others still counts as skipped.
    small = second(beside.replace("discharged 5\n", "sheet 5.00\n"), honest)
    assert small["flags"] == [] and small["issues"]


def test_words_only_the_model_saw_need_an_officer():
    docs = documents(BILL, SUMMARY.replace("Diagnosis: Pneumonia", "~~ ~~"))
    vision.merge(docs[1], dict(kind="discharge", diagnosis="Dengue fever"))
    data = combine(docs, MEMBER, {})
    assert data["fields"]["diagnosis"] == "Dengue fever"
    assert data["issues"] == ["Confirm the diagnosis on the page"]


def test_a_clear_ocr_value_beats_an_unsupported_model_value():
    data = second(BILL, TRANSCRIPT | dict(patient_name="Another Human", age=22))
    assert data["fields"]["patient_name"] == "Example Person"
    assert data["flags"] == []


@pytest.mark.parametrize("answer", [dict(lines="x"), dict(lines=[1]), dict(total={})])
def test_a_malformed_transcript_changes_nothing(monkeypatch, answer):
    docs = documents(BILL, SUMMARY)
    untouched = combine(deepcopy(docs), MEMBER, {})
    monkeypatch.setattr(vision, "look", lambda jpeg: answer)
    vision.read_again(docs, [b"", b""])
    after = combine(docs, MEMBER, {})
    assert after["fields"] == untouched["fields"] and after["flags"] == []


def test_a_dead_reader_leaves_the_first_reading(monkeypatch):
    def dead(jpeg):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(vision, "look", dead)
    assert vision.read_again(documents(BILL, SUMMARY), [b"", b""]) == 0


def test_hosted_reader_sends_its_key_and_counts_its_cost(monkeypatch):
    sent = []

    def post(url, json, headers, timeout, trust_env):
        sent.append((url, json, headers))
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json=dict(
                choices=[dict(message=dict(content='```json\n{"total": 5}\n```'))],
                usage=dict(prompt_tokens=2_000_000, completion_tokens=1_000_000),
            ),
        )

    monkeypatch.setattr(clauses.httpx, "post", post)
    for name, value in dict(
        READER_MODEL="m", READER_KEY="k", READER_INPUT_INR=50, READER_OUTPUT_INR=250
    ).items():
        monkeypatch.setattr(config, name, value)
    clauses.SPENT.clear()
    assert vision.look(b"jpeg") == {"total": 5}
    url, body, headers = sent[0]
    assert headers == {"Authorization": "Bearer k"} and body["model"] == "m"
    image = body["messages"][-1]["content"][0]["image_url"]["url"]
    assert image.startswith("data:image/jpeg;base64,")
    assert clauses.cost_inr() == 350


def test_pipeline_reads_again_only_when_there_is_doubt(monkeypatch):
    pages = documents(BILL.replace("Pharmacy 5,000.00", "5,000.00\nPharmacy"), SUMMARY)
    clean = documents(BILL, SUMMARY)
    looked = []

    def look(jpeg):
        looked.append(jpeg)
        return TRANSCRIPT if jpeg == b"0" else {}

    monkeypatch.setattr(vision, "look", look)
    monkeypatch.setattr(config, "VISION_ENABLED", True)
    monkeypatch.setattr(pipeline, "render", lambda data: [0, 1])

    def run(docs):
        monkeypatch.setattr(
            pipeline,
            "read_safely",
            lambda page: (deepcopy(docs[page[0]]), str(page[0]).encode(), True),
        )
        return pipeline.analyze([b"x"], lambda: MEMBER, {}, lambda i, data: None)

    _, trace, _ = run(clean)
    assert not looked and trace["times"]["vision"] == 0
    result, trace, _ = run(pages)
    assert sorted(looked) == [b"0", b"1"]
    assert result["fraud_flags"] == [] and result["fields"]["total_billed"] == 29500
    assert any("read again" in note for note in trace["notes"])
    assert json.dumps(trace)


def test_reply_must_be_one_of_the_options():
    options = dict(type="string", enum=["room", "unsure"])
    assert (
        clauses.decode('"room"', options) == clauses.decode("room", options) == "room"
    )
    with pytest.raises(ValueError):
        clauses.decode("pay everything", options)
