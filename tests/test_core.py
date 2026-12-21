import httpx
import pytest
from defusedxml.ElementTree import fromstring

from app import clauses, config
from app.core import Core, CoreFault
from app.extract import combine
from app.rules import adjudicate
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
