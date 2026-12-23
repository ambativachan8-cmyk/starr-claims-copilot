"""Starr SOAP 1.1. One session per worker, an immutable request key per officer action."""

import os
import time
from xml.etree import ElementTree as XML

import httpx
from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring

from app import config

SOAP = "http://schemas.xmlsoap.org/soap/envelope/"
NS = "http://starrhealth.example/core/v1"


class CoreFault(Exception):
    pass


def expect(result, field):
    """A maintenance page can arrive as a normal reply. Without its main field, it is a fault."""
    if not result.get(field):
        raise CoreFault("SOAP_FAULT")
    return result


class Core:
    def __init__(self, client=None):
        self.client = client or httpx.Client(timeout=14, trust_env=False)
        self.token = None
        self.calls = 0
        self.expires = 0

    def exchange(self, operation, **fields):
        envelope = XML.Element(f"{{{SOAP}}}Envelope")
        body = XML.SubElement(envelope, f"{{{SOAP}}}Body")
        method = XML.SubElement(body, f"{{{NS}}}{operation}")
        for key, value in fields.items():
            XML.SubElement(method, key).text = str(value)
        response = self.client.post(
            config.CORE_URL,
            content=XML.tostring(envelope),
            headers={
                "Content-Type": "text/xml; charset=utf-8",
                "SOAPAction": operation,
            },
        )
        if response.status_code in (429, 502, 503, 504):
            raise CoreFault("SYSTEM_BUSY")
        try:
            root = fromstring(response.content)
        except DefusedXmlException:
            raise CoreFault("SOAP_FAULT") from None
        result = {
            item.tag.split("}")[-1]: (item.text or "").strip()
            for item in root.iter()
            if len(item) == 0
        }
        if "faultcode" in result or "faultstring" in result:
            for code in [
                "SESSION_EXPIRED",
                "SYSTEM_BUSY",
                "POLICY_NOT_FOUND",
                "INVALID_REQUEST",
            ]:
                if code in str(result):
                    raise CoreFault(code)
            raise CoreFault("SOAP_FAULT")
        response.raise_for_status()
        return result

    def call(self, operation, **fields):
        for attempt in range(5):
            try:
                if (
                    self.calls >= 24
                    or time.monotonic() >= self.expires
                    or not self.token
                ):
                    if not os.getenv("SOAP_USER") or not os.getenv("SOAP_PASSWORD"):
                        raise CoreFault("NOT_CONFIGURED")
                    login = self.exchange(
                        "Login",
                        Username=os.environ["SOAP_USER"],
                        Password=os.environ["SOAP_PASSWORD"],
                    )
                    self.token = expect(login, "SessionToken")["SessionToken"]
                    self.calls = 0
                    self.expires = time.monotonic() + 270
                self.calls += 1
                return self.exchange(operation, SessionToken=self.token, **fields)
            except CoreFault as error:
                if str(error) == "SESSION_EXPIRED":
                    self.token = None
                elif str(error) != "SYSTEM_BUSY":
                    raise
                if attempt == 4:
                    raise
            except (httpx.TransportError, XML.ParseError):
                if attempt == 4:
                    raise
            time.sleep(0.25 * 2**attempt)

    def policy(self, number):
        result = expect(self.call("GetPolicy", PolicyNumber=number), "PolicyNumber")
        if result["PolicyNumber"] != number:
            raise CoreFault("POLICY_MISMATCH")
        return result

    def push(self, claim_id, action):
        receipt = self.call(
            "SubmitClaimDecision",
            ClaimId=claim_id,
            Decision=action["decision"].upper(),
            PayableAmount=action["amount"],
            Remarks="Officer reviewed",
            RequestId=action["request_id"],
        )
        # Kept without a reference, it would look sent and never be sent again.
        return expect(receipt, "ReferenceNumber")

    def status(self, claim_id):
        return self.call("GetClaimStatus", ClaimId=claim_id)
