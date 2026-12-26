"""What code believes, and refuses to believe, from the second reader."""

import json
from copy import deepcopy

import httpx
import pytest

from app import clauses, config, pipeline, vision
from app.combine import combine
from app.readings import unclear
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


def bill(*changes):
    """The honest transcript with some lines changed, by position."""
    lines = [line | dict(change) for line, change in zip(LINES, changes)]
    return TRANSCRIPT | dict(lines=lines + LINES[len(changes) :])


SWAPPED = bill({}, dict(label="Pharmacy"), dict(label="Nursing charges"))
ICU_RENT = bill(dict(label="ICU rent"))
MOVED = bill({}, dict(amount=4100), {}, dict(amount=400))
HALF_RATE = bill(dict(quantity=8, rate="2,500.00"))
# OCR lost the gloves row, so the second reading is allowed to replace the bill.
BROKEN = BILL.replace("Gloves 500.00", "Gloves 50O.O0 ~\n500.00")


@pytest.mark.parametrize("answer", [SWAPPED, ICU_RENT, MOVED, HALF_RATE])
def test_a_bill_ocr_read_completely_keeps_its_names_and_rate(answer):
    found = second(BILL, answer)
    assert found["lines"] == combine(documents(BILL), None, {})["lines"]
    assert found["rooms"][0]["rate"] == 10000 and found["issues"] == []


@pytest.mark.parametrize("answer", [SWAPPED, ICU_RENT, MOVED])
def test_a_balanced_bill_with_other_names_or_amounts_needs_an_officer(answer):
    honest = second(BROKEN, TRANSCRIPT)
    assert honest["issues"] == [] and len(honest["lines"]) == 4
    assert second(BROKEN, answer)["issues"]


def test_a_room_rate_that_is_not_printed_is_not_used():
    assert second(BROKEN, HALF_RATE)["rooms"][0]["rate"] == 10000


def test_a_misread_digit_needs_a_second_reader_or_an_officer():
    misread = BROKEN.replace("Pharmacy 5,000", "Pharmacy 5,008")
    for other, asked in (("Pharmacy 5,000.00", False), ("Pharmacy 5,008.00", True)):
        docs = documents(misread, SUMMARY)
        docs[0]["elsewhere"] = [other]
        vision.merge(docs[0], deepcopy(TRANSCRIPT))
        found = combine(docs, MEMBER, {})
        assert found["fields"]["total_billed"] == 29500 and bool(found["issues"]) == asked


def test_a_model_alone_cannot_clear_a_wrong_age():
    docs = documents(BILL, SUMMARY.replace("Age: 61", "Age: 36"))
    docs[1]["observations"]["age"]["alone"] = True
    vision.merge(docs[1], dict(kind="discharge", age="60"))
    found = combine(docs, MEMBER, {})
    assert found["flags"] == [] and found["issues"] == [unclear("The age", dict(page=1))]


def test_a_procedure_only_the_model_saw_needs_an_officer():
    docs = documents(BILL, SUMMARY)
    vision.merge(docs[1], dict(kind="discharge", procedure="Phaco with lens implant"))
    assert combine(docs, MEMBER, {})["issues"] == [unclear("The procedure", dict(page=1))]


def test_a_row_the_model_does_not_list_is_no_forgery():
    beside = BILL.replace("Pharmacy 5,000.00", "Date discharged 5\n5,000.00\nPharmacy")
    beside = beside.replace("29,500", "69,500")
    honest = TRANSCRIPT | dict(total="69,500.00")
    # The model lists no such row, so an officer looks, and nobody is accused.
    found = second(beside, honest)
    assert found["flags"] == [] and found["issues"]


def test_words_only_the_model_saw_need_an_officer():
    docs = documents(BILL, SUMMARY.replace("Diagnosis: Pneumonia", "~~ ~~"))
    vision.merge(docs[1], dict(kind="discharge", diagnosis="Dengue fever"))
    data = combine(docs, MEMBER, {})
    assert data["fields"]["diagnosis"] == "Dengue fever"
    assert data["issues"] == [unclear("The diagnosis", dict(page=1))]


def test_a_clear_ocr_value_beats_an_unsupported_model_value():
    data = second(BILL, TRANSCRIPT | dict(patient_name="Another Human", age=22))
    assert data["fields"]["patient_name"] == "Example Person"
    assert data["flags"] == []


@pytest.mark.parametrize("answer", [dict(lines="x"), dict(lines=[1]), dict(total={})])
def test_a_malformed_transcript_changes_nothing(monkeypatch, answer):
    docs = documents(BILL, SUMMARY)
    untouched = combine(deepcopy(docs), MEMBER, {})
    monkeypatch.setattr(vision, "look", lambda jpeg, by_hand: answer)
    vision.read_again(docs, [b"", b""])
    after = combine(docs, MEMBER, {})
    assert after["fields"] == untouched["fields"] and after["flags"] == []


def test_a_dead_reader_leaves_the_first_reading(monkeypatch):
    def dead(jpeg, by_hand):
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

    def look(jpeg, by_hand):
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


def test_words_the_model_added_do_not_prove_a_room_rate():
    # The label is the model's own text, so the 2,500 in it was never printed.
    label = "Room rent @ 2,500.00"
    answer = bill(dict(label=label, quantity=8, rate="2,500.00", amount="20,000.00"))
    found = second(BROKEN.replace("Room rent 20,000.00", "Room rent 2O,0O0.00"), answer)
    assert all(room.get("rate") != 2500 for room in found["rooms"])


def handwritten(*amounts, total):
    """What the model reads on a page where OCR reads nothing."""
    names = ("Room rent", "Pharmacy", "Nursing charges")
    lines = [dict(label=n, amount=a) for n, a in zip(names, amounts)]
    return dict(kind="bill", bill_number="H1", lines=lines, total=total, by_hand=True)


def test_handwriting_is_copied_with_a_digit_chart_before_the_form_is_filled(monkeypatch):
    asked = []

    def ask(guide, examples, question, shape, **limits):
        asked.append((guide, question))
        return {"copy": ["कुल १९,०००"]} if len(asked) == 1 else {"total": "19,000"}

    monkeypatch.setattr(vision, "ask", ask)
    assert vision.look(b"page", by_hand=True) == {"total": "19,000", "by_hand": True}
    (_, pictures), (guide, copied) = asked
    kinds = [part["type"] for part in pictures]
    assert kinds == ["image_url", "text"] * 2
    assert pictures[0]["image_url"]["url"].startswith("data:image/png;base64,")
    # The form is filled from the copy alone, so it cannot hold more than the page.
    assert copied == "कुल १९,०००" and "१=1" in guide


@pytest.mark.parametrize("total", ["29,000", "21,000"])
def test_handwriting_is_shown_but_always_confirmed(total):
    """A Hindi 1 read as 9 changes the sum, or changes the row and the total alike."""
    after = second("जय अस्पताल", handwritten("20,000", "5,000", "4,000", total=total))
    assert [line["amount"] for line in after["lines"]] == [20000, 5000, 4000]
    assert after["flags"] == []
    assert any(issue.startswith("The bill amount") for issue in after["issues"])
    unbalanced = any("check the total" in issue for issue in after["issues"])
    assert unbalanced == (total == "21,000")


def test_a_printed_forgery_is_still_named_when_the_page_looked_handwritten():
    forged = BILL.replace("29,500", "69,500")
    honest = second(forged, TRANSCRIPT | dict(total="69,500.00", by_hand=True))
    assert honest["flags"] == ["total_mismatch"]


def test_noise_ocr_read_in_handwriting_is_not_a_forgery():
    noise = "FINAL BILL\nBill No: H1\nPharmacy 48.00\nTotal 4,23,210.00"
    assert combine(documents(noise, SUMMARY), MEMBER, {})["flags"] == ["total_mismatch"]
    docs = documents(noise, SUMMARY)
    for item in (*docs[0]["lines"], docs[0]["total"]):
        item["alone"] = True  # Two readers never see the same noise.
    vision.merge(docs[0], handwritten("20,000", "5,000", "4,000", total="29,000"))
    after = combine(docs, MEMBER, {})
    assert after["flags"] == [] and after["fields"]["total_billed"] == 29000
    assert any(issue.startswith("The bill amount") for issue in after["issues"])
