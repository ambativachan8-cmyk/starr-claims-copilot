import re

import httpx
import pytest
from defusedxml.ElementTree import fromstring

from app import clauses, config
from app.core import Core, CoreFault
from app.extract import combine
from app.rules import adjudicate
from app.vocabulary import ACCIDENT, SPECIFIC_WAIT, treats_listed
from tests.test_rules import BILL, MEMBER, SUMMARY, documents


def test_expiry_busy_lost_ack_and_replay(monkeypatch):
    monkeypatch.setenv("SOAP_USER", "test")
    monkeypatch.setenv("SOAP_PASSWORD", "test")
    monkeypatch.setattr("app.core.time.sleep", lambda seconds: None)
    calls = []
    logins = []

    def soap(request):
        if request.headers["SOAPAction"] == "Login":
            logins.append(True)
            return httpx.Response(
                200, text=f"<SessionToken>{len(logins)}</SessionToken>"
            )
        body = fromstring(request.content)
        calls.append(body.findtext(".//RequestId"))
        if len(calls) == 1:
            return httpx.Response(500, text="<faultcode>SESSION_EXPIRED</faultcode>")
        if len(calls) == 2:
            return httpx.Response(500, text="<faultstring>SYSTEM_BUSY</faultstring>")
        if len(calls) == 3:
            raise httpx.ReadTimeout("Lost response")
        return httpx.Response(200, text="<ReferenceNumber>demo</ReferenceNumber>")

    core = Core(httpx.Client(transport=httpx.MockTransport(soap)))
    result = core.push(
        "TRAIN&1", dict(decision="query", amount=10, request_id="repeatable")
    )
    assert result["ReferenceNumber"] == "demo"
    assert len(logins) == 2 and calls == ["repeatable"] * 4


def test_permanent_fault_does_not_retry(monkeypatch):
    monkeypatch.setenv("SOAP_USER", "test")
    monkeypatch.setenv("SOAP_PASSWORD", "test")
    calls = []

    def soap(request):
        calls.append(request.headers["SOAPAction"])
        if calls[-1] == "Login":
            return httpx.Response(200, text="<SessionToken>one</SessionToken>")
        return httpx.Response(500, text="<faultcode>POLICY_NOT_FOUND</faultcode>")

    core = Core(httpx.Client(transport=httpx.MockTransport(soap)))
    with pytest.raises(CoreFault, match="POLICY_NOT_FOUND"):
        core.policy("UNKNOWN")
    assert calls == ["Login", "GetPolicy"]


def reader(monkeypatch, *answers):
    """Stand in for the local model and record what the app sends it."""
    monkeypatch.setattr(config, "LLM_ENABLED", True)
    queue, sent = list(answers), []

    def respond(url, json, **kwargs):
        sent.append(str(json))
        body = {"choices": [{"message": {"content": f'"{queue.pop(0)}"'}}]}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(clauses.httpx, "post", respond)
    return sent


def judged(bill):
    data = combine(documents(bill, SUMMARY), MEMBER, {})
    wording = {f"{a}.{b}": {} for a in range(1, 8) for b in range(1, 5)}
    policy = dict(plan="SMART", clauses=wording)
    return adjudicate(data, MEMBER, policy, clauses.interpret(data, policy))


def test_reader_prices_an_unknown_line_but_a_human_decides(monkeypatch):
    bill = BILL.replace("Pharmacy", "Physiotherapy")
    sent = reader(monkeypatch, "covered")
    result, trace = judged(bill)
    assert result["payable_amount"] == 15300
    assert result["decision"] == "query"
    assert trace["interpretation"]["readings"][0]["code"] == "4.2"
    assert len(sent) == 1 and "Example Person" not in sent[0]


def test_reader_cannot_invent_an_option_or_override_a_rule(monkeypatch):
    reader(monkeypatch, "pay in full")
    result, trace = judged(BILL.replace("Pharmacy", "Physiotherapy"))
    assert result["decision"] == "query" and result["payable_amount"] == 10800
    # A bill the rules already understand never reaches the model.
    sent = reader(monkeypatch)
    result, trace = judged(BILL)
    assert (result["decision"], result["payable_amount"]) == ("partial", 15300)
    assert not sent


def test_reader_limits_need_exact_words(monkeypatch):
    clause = "Persons aged 65 or above bear 15% of the claim."
    monkeypatch.setattr(clauses, "ask", lambda *args: answer)
    answer = dict(quote="bear 15% of the claim", value=15, unit="percent")
    assert clauses.read_limit("Co-pay", clause)["value"] == 15
    for answer in (
        dict(quote="a co-payment of 15%", value=15, unit="percent"),  # invented words
        dict(quote="bear 15% of the claim", value=65, unit="percent"),  # other number
        dict(quote="5% of the claim", value=5, unit="percent"),  # part of a number
        dict(quote="aged 65 or above", value=65, unit="years"),  # not a percentage
    ):
        assert clauses.read_limit("Co-pay", clause) is None


def test_wording_is_read_once_and_a_wrong_reading_changes_nothing(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(config, "STATE", tmp_path)
    monkeypatch.setattr(config, "LLM_ENABLED", True)
    asked = []
    monkeypatch.setattr(
        clauses,
        "ask",
        lambda *args: asked.append(1) or dict(quote="limit", value=999, unit="percent"),
    )
    page = dict(page=1, text="limit 1 2 10 24 30 61 40,000")
    codes = {f"{a}.{b}": page for a in range(1, 8) for b in range(1, 5)}
    policy = dict(plan="SMART", sha256="x", clauses=codes)
    data = combine(documents(BILL, SUMMARY), MEMBER, {})
    for _ in range(2):
        reading = clauses.interpret(data, policy)
        result, _ = adjudicate(data, MEMBER, policy, reading)
        assert (result["decision"], result["payable_amount"]) == ("partial", 15300)
    assert len(asked) == 7 and reading["state"].startswith("0 of 7")


def test_changed_wording_stops_the_claim_without_the_model():
    page = dict(page=1, text="1 2 12 24 30 61 40,000")
    codes = {f"{a}.{b}": page for a in range(1, 8) for b in range(1, 5)}
    data = combine(documents(BILL, SUMMARY), MEMBER, {})
    result, trace = adjudicate(data, MEMBER, dict(plan="SMART", clauses=codes))
    assert result["decision"] == "query"
    assert trace["issues"] == ["Policy §6.1 no longer matches our rule: Co-pay"]


CLAUSES = {
    "3.1": "Illness within 30 days is not payable. This does not apply to accidents.",
    "3.2": "Cataract, inguinal hernia, knee replacement, hysterectomy and kidney stones "
    "are payable only after 24 months.",
    "5.2": "Cosmetic treatment and self-inflicted injury are excluded.",
}
NO = dict(applies="no", policy_words=None, record_words=None)


def admission(monkeypatch, summary, start="2025-06-01", ask=None, **answer):
    """Judge one admission with the hosted model's reading of the treatment."""
    monkeypatch.setattr(config, "LLM_ENABLED", True)
    monkeypatch.setattr(config, "READER_MODEL", "hosted")
    reply = {"treatment": "", "listed": "none", "3.1": NO, "5.2": NO} | answer
    monkeypatch.setattr(clauses, "ask", ask or (lambda *args, **kwargs: reply))
    member = MEMBER | dict(FirstPolicyStartDate=start)
    data = combine(documents(BILL, summary), member, {})
    texts = {f"{a}.{b}": dict(page=1, text="") for a in range(1, 8) for b in range(1, 5)}
    texts |= {code: dict(page=1, text=text) for code, text in CLAUSES.items()}
    texts["4.1"] = texts["4.3"] = texts["6.1"] = dict(page=1, text="1 2 10 61 40,000")
    texts["3.1"]["text"] += " 30"
    policy = dict(plan="SMART", clauses=texts)
    return adjudicate(data, member, policy, clauses.interpret(data, policy))


def test_the_model_catches_a_listed_treatment_our_words_miss(monkeypatch):
    summary = SUMMARY.replace("Pneumonia", "Uterine bleeding, VH done")
    result, _ = admission(monkeypatch, summary)
    assert result["decision"] == "partial"
    paid = result["payable_amount"]
    found = dict(listed="hysterectomy", treatment="Vaginal hysterectomy")
    result, trace = admission(monkeypatch, summary, **found)
    # It can stop a payment. It can never reject a claim or change the amount.
    assert (result["decision"], result["payable_amount"]) == ("query", paid)
    assert trace["issues"] == [
        "Check clause 3.2: the model reads “Vaginal hysterectomy”, "
        "the policy says “hysterectomy”"
    ]
    # After 24 months the same reading changes nothing.
    result, _ = admission(monkeypatch, summary, "2020-06-01", **found)
    assert result["decision"] == "partial"


def test_a_waiting_period_denies_only_when_both_readers_agree(monkeypatch):
    summary = SUMMARY.replace("Pneumonia", "Pneumonia, old TKR")
    for answer, decision in (
        # Both name it, yet "old" makes it a doubt.
        (dict(listed="knee replacement"), "query"),
        (dict(treatment="Pneumonia"), "query"),
        # Its plain English repeats the old surgery, yet it answered none.
        (dict(treatment="Pneumonia after total knee replacement"), "query"),
    ):
        assert admission(monkeypatch, summary, **answer)[0]["decision"] == decision
    given = SUMMARY.replace("Pneumonia", "Severe OA, TKR right")
    agreed = dict(listed="knee replacement", treatment="Right total knee replacement")
    assert admission(monkeypatch, given, **agreed)[0]["decision"] == "reject"
    assert admission(monkeypatch, given)[0]["decision"] == "query"
    # Without a model, a past mention is a doubt and a plain one is a denial.
    monkeypatch.setattr(config, "READER_MODEL", "")
    reading = dict(state="", readings=[])
    for text, decision in (("Pneumonia, old TKR", "query"), ("TKR right", "reject")):
        data = combine(documents(BILL, SUMMARY.replace("Pneumonia", text)), MEMBER, {})
        member = MEMBER | dict(FirstPolicyStartDate="2025-06-01")
        page = dict(page=1, text="1 2 10 24 30 61 40,000")
        codes = {f"{a}.{b}": page for a in range(1, 8) for b in range(1, 5)}
        policy = dict(plan="SMART", clauses=codes)
        assert adjudicate(data, member, policy, reading)[0]["decision"] == decision


def test_excluded_care_always_needs_an_officer_and_quotes_are_checked(monkeypatch):
    def excluded(applies, policy_words, record_words):
        words = dict(policy_words=policy_words, record_words=record_words)
        return {"5.2": dict(applies=applies) | words}

    real = excluded("Yes", "Cosmetic treatment", "Pneumonia")
    result, trace = admission(monkeypatch, SUMMARY, **real)
    assert result["decision"] == "query" and "“Cosmetic treatment”" in trace["issues"][0]
    # Invented words are never shown, but the doubt still reaches an officer.
    invented = excluded(True, "dental treatment", "nose reshaping")
    result, trace = admission(monkeypatch, SUMMARY, **invented)
    assert result["decision"] == "query"
    assert "dental" not in str(trace["issues"]) and "nose" not in str(trace["issues"])


def test_a_silent_model_is_never_a_silent_payment(monkeypatch):
    def down(*args, **kwargs):
        raise httpx.ConnectError("down")

    result, trace = admission(monkeypatch, SUMMARY, ask=down)
    assert result["decision"] == "query" and "could not be reached" in trace["issues"][0]
    # Past the 24 months clause 3.2 cannot apply, so the rules are enough.
    result, _ = admission(monkeypatch, SUMMARY, "2020-06-01", ask=down)
    assert result["decision"] == "partial"


def test_an_empty_reply_is_an_error_the_desk_expects():
    with pytest.raises(ValueError):
        clauses.decode(None, clauses.CARE_ANSWER)


def test_listed_treatments_by_common_name():
    for words in (
        "TKR right",
        "Phaco with IOL",
        "Motiyabind right eye",
        "NDVH",
        "TAH with BSO",
        "Left PCNL",
        "Renal lower calyceal calculus",
        "Stone in left ureter",
    ):
        assert re.search(SPECIFIC_WAIT, words, re.I), words
    for words in (
        "Total hip replacement",
        "Umbilical hernia",
        "Gall stones with renal failure",
        "Phacomatosis",
        "Femoral hernia groin",
    ):
        assert not re.search(SPECIFIC_WAIT, words, re.I), words


def test_a_past_or_planned_treatment_is_not_the_one_given_now():
    for words in (
        "Dengue, k/c/o B/L TKR 2018",
        "CAD-TVD, cataract surgery planned next month · CABG",
        "Vault prolapse following hysterectomy",
        "Renal calculus ruled out on CT",
    ):
        assert re.search(SPECIFIC_WAIT, words, re.I) and not treats_listed(words), words
    for words in ("k/c/o cataract · Phaco with IOL", "Old TKR left · TKR right"):
        assert treats_listed(words), words


def test_accidents_in_everyday_words():
    for words in ("Slipped in bathroom, # NOF", "Seedhi se gir gaye", "# shaft femur"):
        assert re.search(ACCIDENT, words, re.I), words
    for words in ("Slipped disc L4-L5", "Bed # 12", "Fever with chills"):
        assert not re.search(ACCIDENT, words, re.I), words
