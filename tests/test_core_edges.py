"""How the desk behaves when the core is busy, gone, misconfigured or answers wrongly."""

import httpx
import pytest

from app import core as core_module
from app.core import Core, CoreFault

LOGIN = httpx.Response(200, text="<SessionToken>one</SessionToken>")
RECORD = "<R><PolicyNumber>{}</PolicyNumber><Plan>SMART</Plan></R>"
ACTION = dict(decision="partial", amount=15300, request_id="same-key")


@pytest.fixture
def connect(monkeypatch):
    """A core that gives these answers in turn. The last one repeats."""
    monkeypatch.setenv("SOAP_USER", "test")
    monkeypatch.setenv("SOAP_PASSWORD", "test")
    waits, calls = [], []
    monkeypatch.setattr(core_module.time, "sleep", waits.append)

    def with_answers(*answers):
        def soap(request):
            calls.append(request.headers["SOAPAction"])
            if calls[-1] == "Login":
                return LOGIN
            answer = answers[min(len(calls) - calls.count("Login"), len(answers)) - 1]
            if isinstance(answer, Exception):
                raise answer
            return answer

        return Core(httpx.Client(transport=httpx.MockTransport(soap))), calls, waits

    return with_answers


@pytest.mark.parametrize("status", [429, 502, 503, 504])
def test_a_busy_server_is_asked_again_whatever_its_page_says(connect, status):
    busy = httpx.Response(status, text="<html><p>Try later</p></html>")
    core, calls, waits = connect(busy, busy, httpx.Response(200, text=RECORD.format("P1")))
    assert core.policy("P1")["Plan"] == "SMART"
    assert calls == ["Login"] + ["GetPolicy"] * 3 and waits == [0.25, 0.5]


@pytest.mark.parametrize(
    "answer, error",
    [
        (httpx.Response(503), CoreFault),
        (httpx.ConnectTimeout("gone"), httpx.ConnectTimeout),
    ],
)
def test_five_tries_and_then_the_fault_is_reported(connect, answer, error):
    core, calls, waits = connect(answer)
    with pytest.raises(error):
        core.push("CLAIM", ACTION)
    assert calls.count("SubmitClaimDecision") == 5 and waits == [0.25, 0.5, 1, 2]


@pytest.mark.parametrize("missing", ["SOAP_USER", "SOAP_PASSWORD"])
def test_half_a_login_is_no_login(connect, monkeypatch, missing):
    core, calls, _ = connect(LOGIN)
    monkeypatch.delenv(missing)
    with pytest.raises(CoreFault, match="NOT_CONFIGURED"):
        core.policy("P1")
    assert calls == []


def test_the_record_of_another_policy_is_refused(connect):
    core, *_ = connect(httpx.Response(200, text=RECORD.format("P2")))
    with pytest.raises(CoreFault, match="POLICY_MISMATCH"):
        core.policy("P1")


def test_a_session_is_renewed_before_the_core_ends_it(connect, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(core_module.time, "monotonic", lambda: now[0])
    core, calls, _ = connect(httpx.Response(200, text=RECORD.format("P1")))
    for _ in range(24):
        core.policy("P1")
    assert calls.count("Login") == 1
    core.policy("P1")
    assert calls.count("Login") == 2
    now[0] += 269
    core.policy("P1")
    assert calls.count("Login") == 2
    now[0] += 1
    core.policy("P1")
    assert calls.count("Login") == 3
