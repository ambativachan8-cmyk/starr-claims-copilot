"""Test only. Plays Google's metadata server, AWS STS and the hosted model for compose_check.

The desk keeps its production settings. Inside its container three production addresses lead
here, and a certificate made for one run stands in for the public ones. The replies are
canned, so this proves the connection and its failures, never how well a model reads.
"""

import base64
import json
import re
import secrets
import ssl
import subprocess
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

NAMES = ("sts.ap-south-1.amazonaws.com", "bedrock-mantle.ap-south-1.api.aws")
# The desk renews ten minutes early, so a loan this long is renewed after ten seconds.
LOAN = timedelta(minutes=10, seconds=10)
LONG_AGO = datetime.min.replace(tzinfo=timezone.utc)
# (words in the question, where the clause prints the answer, unit)
LIMITS = [
    ("normal room", r"([\d,]+)\D* per day for a normal room", "rupees"),
    ("For ICU", r"([\d,]+)\D* per day for ICU", "rupees"),
    ("cataract limit", r"([\d,]+) per eye", "rupees"),
    ("co-payment percentage", r"(\d+)%", "percent"),
    ("what age", r"aged (\d+)", "years"),
    ("How many days", r"(\d+) days", "days"),
    ("How many months", r"(\d+) months", "months"),
]
NO = dict(applies="no", policy_words=None, record_words=None)
CARE = {"treatment": "pneumonia", "listed": "none", "3.1": NO, "5.2": NO}


def make_certificate(root):
    names = ",".join("DNS:" + name for name in NAMES)
    command = "openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=pretend-cloud"
    extensions = [f"subjectAltName={names}", "keyUsage=digitalSignature,keyCertSign"]
    for extension in extensions:
        command += " -addext " + extension
    files = ["-keyout", str(root / "cloud.key"), "-out", str(root / "cloud.pem")]
    subprocess.run([*command.split(), *files], check=True, capture_output=True)


def read_limit(question):
    clause, asked = question.removeprefix("Clause: ").split("\nQuestion: ")
    for words, pattern, unit in LIMITS:
        if words in asked:
            found = re.search(pattern, clause)
            if not found:
                return dict(quote=clause, value=0, unit="none")
            value = int(found[1].replace(",", ""))
            unit = "percent" if "%" in found[0] else unit
            return dict(quote=found[0], value=value, unit=unit)


def answer(question):
    if isinstance(question, list):  # a page image
        image = question[0]["image_url"]["url"].removeprefix("data:image/jpeg;base64,")
        assert base64.b64decode(image, validate=True).startswith(b"\xff\xd8")
        return json.dumps(dict(kind="other"))
    if question.startswith("Clause: "):
        return json.dumps(read_limit(question))
    if question.startswith("Clauses:"):
        return json.dumps(CARE)
    return "covered"


class PretendCloud(BaseHTTPRequestHandler):
    loans = {}  # session name: when it ends
    trouble = None  # a file holding none, down or revoked

    def log_message(self, *_):
        pass

    def do_GET(self):
        """Google's metadata server says who this machine is."""
        assert self.headers["Metadata-Flavor"] == "Google"
        self.reply(200, "who-we-are")

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        trouble = self.trouble.read_text().strip()
        if self.path == "/":
            return self.lend(body, trouble)
        address = base64.b64decode(self.headers["Authorization"].split("api-key-")[1])
        session = re.search(r"Security-Token=([\w-]+)", address.decode())[1]
        late = datetime.now(timezone.utc) > self.loans.get(session, LONG_AGO)
        # A revocation ends every loan made before it.
        if late or trouble == "revoked" and not session.startswith("revoked"):
            return self.reply(403, "expired or revoked")
        if trouble == "down":
            return self.reply(500, "down")
        messages = json.loads(body)["messages"]
        message = dict(content=answer(messages[-1]["content"]))
        self.reply(200, json.dumps(dict(choices=[dict(message=message)])))

    def lend(self, body, trouble):
        """AWS STS checks the identity and lends a role for a short time."""
        assert "WebIdentityToken=who-we-are" in body and "starr-reader" in body
        session = f"{trouble}-{secrets.token_hex(8)}"
        self.loans[session] = ends = datetime.now(timezone.utc) + LOAN
        print("Lent the role, session", session, flush=True)
        self.reply(
            200,
            f"""<Reply xmlns="https://sts.amazonaws.com/doc/2011-06-15/"><Credentials>
            <AccessKeyId>PRETEND</AccessKeyId><SecretAccessKey>PRETEND</SecretAccessKey>
            <SessionToken>{session}</SessionToken>
            <Expiration>{ends:%Y-%m-%dT%H:%M:%SZ}</Expiration></Credentials></Reply>""",
        )

    def reply(self, status, text):
        self.send_response(status)
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text.encode())


def serve(root, plain=80, secure=443):
    PretendCloud.trouble = root / "trouble"
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(root / "cloud.pem", root / "cloud.key")
    for port in (plain, secure):
        server = ThreadingHTTPServer(("0.0.0.0", port), PretendCloud)
        if port == secure:
            server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
