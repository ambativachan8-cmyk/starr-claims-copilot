import httpx
import pytest
from defusedxml.ElementTree import fromstring

from app.core import Core, CoreFault
from app import clauses, config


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


def test_model_cannot_invent_citation(monkeypatch):
    monkeypatch.setattr(config, "LLM_ENABLED", True)

    def response(*args, **kwargs):
        return httpx.Response(
            200,
            json={"content": '"9.9 fabricated"'},
            request=httpx.Request("POST", "http://localhost"),
        )

    monkeypatch.setattr(clauses.httpx, "post", response)
    trace = dict(
        policy={
            "clauses": {
                code: {"text": "nursing charges"} for code in ["4.1", "4.2", "5.1"]
            }
        },
        lines=[{"label": "Nursing charges"}],
    )
    assert "discarded" in clauses.interpret(trace)["state"]
