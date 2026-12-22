"""The hosted reader's key, made fresh on the server so that no AWS key is ever stored.

1. Google tells this virtual machine who it is, in a signed identity token.
2. AWS checks that token and lends us one narrow role for an hour.
3. We sign a request with the loan. The signed address is the bearer token Bedrock accepts.

Everything stays in memory. Any failure is an httpx.HTTPError or a ValueError, which the
callers already treat as "no reader", so the desk carries on with rules only.
"""

import base64
import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from threading import Lock
from urllib.parse import quote

import httpx
from defusedxml import ElementTree as XML

from app import config

# Only this module asks for this address, and nothing a visitor sends can change it.
IDENTITY_URL = "http://169.254.169.254/computeMetadata/v1/instance/service-accounts/default/identity"
# The role's trust policy names this same audience. See docs/HOSTING.md.
AUDIENCE = "starr-claims-desk"
# A bearer token works only in the region it was signed for. Claims stay in Mumbai.
REGION = "ap-south-1"
HOST = "bedrock.amazonaws.com"
RENEW_EARLY = timedelta(minutes=10)
# After a failure, wait before asking again. A silent server then slows one call, not all.
PAUSE = timedelta(seconds=30)
LONG_AGO = datetime.min.replace(tzinfo=timezone.utc)

lock = Lock()
held = dict(token="", expires=LONG_AGO, try_after=LONG_AGO)


def bearer():
    """The current key for the hosted reader. Safe to call from several threads."""
    if not config.READER_ROLE:
        return config.READER_KEY
    with lock:
        now = datetime.now(timezone.utc)
        if now + RENEW_EARLY >= held["expires"] and now >= held["try_after"]:
            try:
                loan = borrow_role(identity_token())
                held.update(token=sign(loan, now), expires=loan["expires"])
            except (httpx.HTTPError, ValueError):
                held["try_after"] = datetime.now(timezone.utc) + PAUSE
                # An early renewal may fail quietly while the old token still works.
                if now >= held["expires"]:
                    raise
        if now >= held["expires"]:
            raise httpx.HTTPError("The AWS role could not be borrowed a moment ago")
        return held["token"]


def forget(token):
    """Bedrock refused this key, so the next caller borrows again. Another thread may have
    done so already, and its newer key stays."""
    with lock:
        if held["token"] == token:
            held["expires"] = LONG_AGO


def identity_token():
    """Ask Google's metadata server, which only this machine can reach, who we are."""
    response = httpx.get(
        IDENTITY_URL,
        params=dict(audience=AUDIENCE, format="full"),
        headers={"Metadata-Flavor": "Google"},
        timeout=5,
        trust_env=False,
    )
    return response.raise_for_status().text.strip()


def borrow_role(identity):
    """Swap the identity token for one hour of READER_ROLE. This call needs no AWS key."""
    response = httpx.post(
        f"https://sts.{config.READER_STS_REGION}.amazonaws.com/",
        data=dict(
            Action="AssumeRoleWithWebIdentity",
            Version="2011-06-15",
            RoleArn=config.READER_ROLE,
            RoleSessionName="starr-claims-desk",
            WebIdentityToken=identity,
        ),
        timeout=10,
        trust_env=False,
    )
    response.raise_for_status()
    try:
        reply = XML.fromstring(response.content)
    except XML.ParseError:
        raise ValueError("AWS sent an unreadable reply") from None
    key, secret, session, expires = (
        reply.findtext(f".//{{*}}Credentials/{{*}}{name}") or ""
        for name in ("AccessKeyId", "SecretAccessKey", "SessionToken", "Expiration")
    )
    if not (key and secret and session):
        raise ValueError("AWS sent no credentials")
    return dict(
        key=key, secret=secret, session=session, expires=datetime.fromisoformat(expires)
    )


def sign(loan, now):
    """AWS Signature Version 4 on one fixed address, the recipe AWS's own generator uses."""
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    scope = f"{stamp[:8]}/{REGION}/bedrock/aws4_request"
    fields = {
        "Action": "CallWithBearerToken",
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
        "X-Amz-Credential": f"{loan['key']}/{scope}",
        "X-Amz-Date": stamp,
        # Twelve hours is the most AWS allows. The loan ends first, and the token with it.
        "X-Amz-Expires": "43200",
        "X-Amz-Security-Token": loan["session"],
        "X-Amz-SignedHeaders": "host",
    }
    query = "&".join(
        f"{name}={quote(fields[name], safe='')}" for name in sorted(fields)
    )
    request = f"POST\n/\n{query}\nhost:{HOST}\n\nhost\n{sha256('')}"
    message = f"AWS4-HMAC-SHA256\n{stamp}\n{scope}\n{sha256(request)}"
    secret = ("AWS4" + loan["secret"]).encode()
    for part in (*scope.split("/"), message):
        secret = hmac.digest(secret, part.encode(), "sha256")
    address = f"{HOST}/?{query}&X-Amz-Signature={secret.hex()}&Version=1"
    return "bedrock-api-key-" + base64.b64encode(address.encode()).decode()


def sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()
