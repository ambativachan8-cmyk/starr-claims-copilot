"""The claim chat shows an answer only when the evidence it names carries it."""

from types import SimpleNamespace

import httpx
import pytest

from app import chat, config, desk
from app.extract import combine
from app.rules import adjudicate
from tests.test_rules import BILL, MEMBER, SUMMARY, documents
from scripts.sample_policy import policy


@pytest.fixture
def claim(monkeypatch):
    monkeypatch.setattr(config, "LLM_ENABLED", True)
    monkeypatch.setattr(config, "READER_MODEL", "hosted")
    docs = documents(BILL, SUMMARY)
    result, trace = adjudicate(combine(docs, MEMBER, {}), MEMBER, policy())
    return trace | dict(docs=docs), result


def cite(claim, words):
    facts = chat.evidence(*claim)
    return f"E{next(n for n, (text, _) in enumerate(facts, 1) if words in text)}"


def reply(monkeypatch, **answer):
    monkeypatch.setattr(chat, "ask", lambda *args, **options: answer)


def test_supported_answer_links_to_the_printed_row(claim, monkeypatch):
    nursing = cite(claim, "Bill line Nursing")
    reply(monkeypatch, answer="Nursing was cut from ₹4,000 to ₹1,800.", cites=[nursing])
    found = chat.grounded(*claim, "Why was nursing cut?")
    assert found["sources"][0]["page"] == 0


@pytest.mark.parametrize(
    "text,cites",
    [
        ("Nursing was paid ₹9,999.", None),  # a number that is not in the evidence
        ("Nursing was cut.", []),  # no evidence named
        ("Nursing was cut.", ["E9999"]),  # evidence that does not exist
        ("Nursing was cut.", ["everything"]),
        ("", None),
    ],
)
def test_unsupported_answers_are_dropped(claim, monkeypatch, text, cites):
    default = [cite(claim, "Bill line Nursing")]
    reply(monkeypatch, answer=text, cites=default if cites is None else cites)
    assert chat.grounded(*claim, "Why?") is None


def test_chat_survives_a_dead_model(claim, monkeypatch):
    def dead(*args, **options):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(chat, "ask", dead)
    assert chat.grounded(*claim, "Why?") is None


@pytest.mark.parametrize(
    "question,expected",
    [
        ("Why was nursing reduced?", "Nursing"),
        ("What did the hospital charge for the pharmacy?", "Pharmacy"),
        ("What was the diagnosis?", "Diagnosis: Pneumonia"),
        ("How long was the room stay?", "a day for 2 days"),
        ("Is there any fraud?", "no flag"),
        ("Why was this approved?", "Proposal: "),
        ("Who won the cricket match?", "couldn't find"),
        ("Why was physiotherapy not paid?", "couldn't find"),
        ("Why is the ambulance deducted?", "couldn't find"),
        ("Why was the payout reduced?", "Largest deduction"),
        ("Why is the payable amount so low?", "Largest deduction"),
        ("What is the biggest deduction?", "Largest deduction"),
        ("How is the payable amount calculated?", "Proposal: "),
        ("Why was 2,200 deducted?", "Nursing"),
        ("Why was 2,201 deducted?", "couldn't find"),
        ("How much was billed for the MRI?", "couldn't find"),
        ("How much was billed in total?", "Printed ₹"),
        ("What is the patient's blood group?", "couldn't find"),
    ],
)
def test_without_a_model_the_desk_still_finds_the_right_evidence(
    claim, monkeypatch, question, expected
):
    monkeypatch.setattr(config, "LLM_ENABLED", False)
    trace, result = claim
    job = SimpleNamespace(trace=trace, result=result)
    assert expected in desk.answer(job, question)["text"]


def test_a_question_about_one_expense_gets_that_expense(claim):
    trace, result = claim
    names = ["Nursing charges", "Diet charges for attendant", "Attendant charges"]
    rows = [trace["lines"][0] | dict(label=name) for name in names]
    job = SimpleNamespace(trace=trace | dict(lines=rows), result=result)
    reply = desk.answer(job, "Why was the attendant charge not paid?")
    assert reply["text"].startswith("Attendant charges")
