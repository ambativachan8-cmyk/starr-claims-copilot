"""The borrowed AWS key. Google and AWS are played by a stub, so nothing leaves the machine."""

import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import aws_key, clauses, config

ROLE = "arn:aws:iam::123456789012:role/starr-reader"
LOAN = dict(
    key="AKIDEXAMPLE",
    secret="wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY",
    session="session/token+with==signs",
)


class Cloud:
    """Answers as the metadata server and as AWS, and remembers what it was asked."""

    def __init__(self):
        self.asked = []
        self.identity = self.loan = 200
        self.minutes = 60
        self.body = None

    def get(self, url, params, headers, **options):
        assert headers == {"Metadata-Flavor": "Google"} and not options["trust_env"]
        self.asked.append("google")
        request = httpx.Request("GET", url, params=params)
        assert request.url.host == "169.254.169.254"
        return httpx.Response(self.identity, text="who-we-are\n", request=request)

    def post(self, url, data, **options):
        self.asked.append(url)
        assert data["WebIdentityToken"] == "who-we-are" and data["RoleArn"] == ROLE
        expires = datetime.now(timezone.utc) + timedelta(minutes=self.minutes)
        body = f"""<AssumeRoleWithWebIdentityResponse
            xmlns="https://sts.amazonaws.com/doc/2011-06-15/">
            <AssumeRoleWithWebIdentityResult><Credentials>
            <AccessKeyId>{LOAN["key"]}{len(self.asked)}</AccessKeyId>
            <SecretAccessKey>{LOAN["secret"]}</SecretAccessKey>
            <SessionToken>{LOAN["session"]}</SessionToken>
            <Expiration>{expires:%Y-%m-%dT%H:%M:%SZ}</Expiration>
            </Credentials></AssumeRoleWithWebIdentityResult>
            </AssumeRoleWithWebIdentityResponse>"""
        request = httpx.Request("POST", url)
        body = body if self.body is None else self.body
        return httpx.Response(self.loan, text=body, request=request)


@pytest.fixture
def cloud(monkeypatch):
    cloud = Cloud()
    monkeypatch.setattr(aws_key.httpx, "get", cloud.get)
    monkeypatch.setattr(aws_key.httpx, "post", cloud.post)
    monkeypatch.setattr(config, "READER_ROLE", ROLE)
    fresh = dict(token="", expires=aws_key.LONG_AGO, try_after=aws_key.LONG_AGO)
    monkeypatch.setattr(aws_key, "held", fresh)
    return cloud


def test_without_a_role_the_configured_key_is_used(cloud, monkeypatch):
    monkeypatch.setattr(config, "READER_ROLE", "")
    monkeypatch.setattr(config, "READER_KEY", "typed-key")
    assert aws_key.bearer() == "typed-key" and not cloud.asked


def test_signature_matches_the_one_aws_makes():
    # Signed with AWS's own library, botocore 1.45.6, for these inputs.
    token = aws_key.sign(LOAN, datetime(2026, 12, 22, 10, tzinfo=timezone.utc))
    address = base64.b64decode(token.removeprefix("bedrock-api-key-")).decode()
    assert address.startswith("bedrock.amazonaws.com/?Action=CallWithBearerToken&")
    assert "%2Fap-south-1%2Fbedrock%2Faws4_request" in address
    assert address.endswith(
        "&X-Amz-Signature="
        "95a8327dbc65f3524e92a0bc8ac4a09b7079837aec7c3967d83807538f76d878&Version=1"
    )


def test_one_loan_serves_many_threads_until_it_is_nearly_over(cloud, monkeypatch):
    monkeypatch.setattr(config, "READER_STS_REGION", "ap-southeast-2")
    with ThreadPoolExecutor(8) as pool:
        tokens = set(pool.map(lambda _: aws_key.bearer(), range(40)))
    assert len(tokens) == 1
    assert cloud.asked == ["google", "https://sts.ap-southeast-2.amazonaws.com/"]
    soon = datetime.now(timezone.utc) + timedelta(minutes=5)
    aws_key.held["expires"] = soon
    assert aws_key.bearer() not in tokens and len(cloud.asked) == 4


def test_a_failed_early_renewal_keeps_the_working_token(cloud):
    cloud.minutes = 5
    token = aws_key.bearer()
    cloud.loan = 503
    # AWS is asked once, then left alone for a while, so it cannot slow every page.
    assert {aws_key.bearer() for _ in range(5)} == {token} and len(cloud.asked) == 4
    aws_key.held["expires"] = datetime.now(timezone.utc)
    with pytest.raises(httpx.HTTPError):
        aws_key.bearer()
    assert len(cloud.asked) == 4
    aws_key.held["try_after"] = datetime.now(timezone.utc)
    cloud.loan = 200
    assert aws_key.bearer() != token


def test_a_key_bedrock_refuses_is_replaced_once(cloud, monkeypatch):
    monkeypatch.setattr(config, "READER_MODEL", "hosted")
    refused = {aws_key.bearer()}

    def post(url, headers=None, **options):
        if "sts." in url:
            return cloud.post(url, **options)
        key = headers["Authorization"].removeprefix("Bearer ")
        reply = dict(choices=[dict(message=dict(content="yes"))])
        request = httpx.Request("POST", url)
        return httpx.Response(403 if key in refused else 200, json=reply, request=request)

    monkeypatch.setattr(clauses.httpx, "post", post)
    assert clauses.ask("", [], "", dict(enum=["yes"])) == "yes"
    assert cloud.asked.count("google") == 2
    # A role with too few rights is refused every time. That must end, not loop.
    refused = type("Everything", (), dict(__contains__=lambda *_: True))()
    with pytest.raises(httpx.HTTPStatusError):
        clauses.ask("", [], "", dict(enum=["yes"]))
    assert cloud.asked.count("google") == 3


@pytest.mark.parametrize(
    "trouble",
    [
        dict(identity=404),
        dict(loan=400),
        dict(body="not xml"),
        dict(body="<empty/>"),
    ],
)
def test_trouble_is_an_error_the_desk_already_handles(cloud, trouble):
    vars(cloud).update(trouble)
    with pytest.raises((httpx.HTTPError, ValueError)) as caught:
        aws_key.bearer()
    assert "who-we-are" not in str(caught.value) and LOAN["secret"] not in str(caught)


def test_a_silent_model_is_left_alone_for_a_minute(monkeypatch):
    calls = []

    def silent(url, **options):
        calls.append(url)
        raise httpx.ReadTimeout("No answer")

    monkeypatch.setattr(clauses, "silence", dict(count=0, until=0.0))
    monkeypatch.setattr(clauses.httpx, "post", silent)
    for _ in range(5):
        with pytest.raises(httpx.HTTPError):
            clauses.ask("", [], "", dict(enum=["yes"]))
    assert len(calls) == 2
    # A minute later one call tries again, and an answer ends the silence.
    answer = dict(choices=[dict(message=dict(content="yes"))])
    monkeypatch.setattr(
        clauses.httpx,
        "post",
        lambda url, **options: httpx.Response(
            200, json=answer, request=httpx.Request("POST", url)
        ),
    )
    clauses.silence["until"] = 0.0
    assert clauses.ask("", [], "", dict(enum=["yes"])) == "yes"
    assert clauses.silence["count"] == 0


def test_the_model_stops_for_the_day_once_its_budget_is_spent(
    cloud, monkeypatch, tmp_path
):
    usage = dict(prompt_tokens=1_000_000, completion_tokens=0)
    reply = dict(choices=[dict(message=dict(content="yes"))], usage=usage)
    monkeypatch.setattr(config, "READER_INPUT_INR", 60)
    monkeypatch.setattr(config, "READER_DAILY_INR", 100)
    monkeypatch.setattr(config, "READER_TOTAL_INR", 150)
    monkeypatch.setattr(clauses, "LEDGER", tmp_path / "spend.json")
    monkeypatch.setattr(
        clauses.httpx,
        "post",
        lambda url, **options: httpx.Response(
            200, json=reply, request=httpx.Request("POST", url)
        ),
    )
    for _ in range(2):
        clauses.ask("", [], "", dict(enum=["yes"]))
    with pytest.raises(httpx.HTTPError):
        clauses.ask("", [], "", dict(enum=["yes"]))
    # The next day it may start again, until the total is used up as well.
    clauses.LEDGER.write_text('{"2026-01-01": 120}')
    assert clauses.ask("", [], "", dict(enum=["yes"])) == "yes"
    with pytest.raises(httpx.HTTPError):
        clauses.ask("", [], "", dict(enum=["yes"]))


def test_no_metadata_server_is_an_error_the_desk_already_handles(cloud, monkeypatch):
    def unreachable(*_, **__):
        raise httpx.ConnectTimeout("No metadata server")

    monkeypatch.setattr(aws_key.httpx, "get", unreachable)
    with pytest.raises(httpx.HTTPError):
        aws_key.bearer()
