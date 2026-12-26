"""Server-rendered review desk. Human decisions never replace automated proposals."""

import io
import math
import secrets
import statistics
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import RedirectResponse
from fastapi.security import HTTPBasic
from fastapi.templating import Jinja2Templates
from PIL import Image, ImageDraw
from sqlalchemy import func, select, update
from sqlalchemy.orm import aliased

from app import chat, config
from app.database import SessionFactory
from app.combine import AMOUNT, TOTAL
from app.extract import CONTRADICTED, UNREADABLE
from app.files import MAX_BATCH, MAX_FILE
from app.jobs import enqueue, log
from app.models import EvalJob, Event, Hospital, new_job_id
from app.rulebook import RULEBOOKS, rules_on
from app.rules import CLAIM_TYPES, indian, rupees
from app.schemas import Decision, Identifier
from app.worker import flag_copies, hospital_key, side

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.filters["money"] = lambda n: "—" if n is None else "₹" + indian(n)
INDIA = timezone(timedelta(hours=5, minutes=30))
templates.env.filters["india"] = lambda at: (
    at.replace(tzinfo=at.tzinfo or timezone.utc)
    .astimezone(INDIA)
    .strftime("%d %b, %H:%M")
)
templates.env.globals.update(
    claim_types=CLAIM_TYPES,
    channels=dict(
        eval="Received by API",
        desk="Uploaded here",
        history="Earlier claim",
        trial="Evaluator's trial claim",
    ),
    stages=dict(
        ingest="Reading pages",
        policy="Core lookup",
        llm="Clause reader",
        vision="Second reading",
        rules="Rules and checks",
        download="Downloading files",
    ),
    next_steps=dict(
        duplicate_bill="Compare this invoice with the earlier claim before paying either.",
        impossible_dates="Ask the hospital to confirm the admission and discharge dates.",
        total_mismatch="Ask the hospital for a corrected bill. The estimate uses the lines.",
        name_age_mismatch="Confirm that every page belongs to the insured person.",
    ),
)
security = HTTPBasic(auto_error=False)

# Ten wrong passwords from one address in fifteen minutes, and that address has to wait.
WRONG_LOGINS = {}
WRONG_LIMIT, WRONG_SECONDS = 10, 900


def visitor(request):
    """Where a request comes from. Caddy adds the real address at the end of the header."""
    address = request.headers.get("x-forwarded-for", request.client.host)
    address = address.split(",")[-1].strip()
    # One IPv6 customer has billions of addresses, so only the network part counts.
    return ":".join(address.split(":")[:4]) if ":" in address else address


def recent_wrong_logins(address):
    since = monotonic() - WRONG_SECONDS
    for known, times in list(WRONG_LOGINS.items()):
        if times[-1] < since:
            WRONG_LOGINS.pop(known, None)
    return [at for at in WRONG_LOGINS.get(address, []) if at > since]


def officer(request: Request, credentials=Depends(security)):
    local = request.client.host in (
        "127.0.0.1",
        "::1",
        "testclient",
    ) and request.url.hostname in ("127.0.0.1", "localhost", "testserver")
    request.state.officer = "officer"
    if not (local and not config.PUBLIC_BASE_URL and not config.OFFICERS):
        address = visitor(request)
        wrong = recent_wrong_logins(address)
        if len(wrong) >= WRONG_LIMIT:
            raise HTTPException(429, "Too many wrong passwords. Try again in 15 minutes")
        expected = config.OFFICERS.get(credentials.username) if credentials else None
        if not expected or not secrets.compare_digest(
            credentials.password.encode(), expected.encode()
        ):
            if credentials:  # A browser asks once without a password. That is no guess.
                WRONG_LOGINS.setdefault(address, []).append(monotonic())
            raise HTTPException(
                401,
                "Officer login required. Reviewers: the test login is in the project README.",
                headers={"WWW-Authenticate": "Basic"},
            )
        request.state.officer = credentials.username
    if request.method == "POST":
        origin = request.headers.get("origin")
        if (
            origin and urlsplit(origin).netloc != request.url.netloc
        ) or request.headers.get("sec-fetch-site") == "cross-site":
            raise HTTPException(403)


router = APIRouter(dependencies=[Depends(officer)])


def is_evaluator(request):
    return request.state.officer == config.EVALUATOR


def own_side(request):
    """A wall down the middle of the desk. The evaluator sees trial claims and nothing else,
    and those stay out of the officers' queue. Every query for a claim goes through here."""
    trial = EvalJob.channel == "trial"
    return trial if is_evaluator(request) else ~trial


def get_job(session, request, key):
    job = session.scalar(select(EvalJob).where(EvalJob.id == key, own_side(request)))
    if not job:
        raise HTTPException(404, "Unknown review")
    return job


def decided(action):
    """A saved query still waits for its outcome, so it is not a final decision."""
    return bool(action) and action["decision"] != "query"


def span(seconds):
    """A waiting time in the unit an officer would use."""
    for size, unit in ((86400, "days"), (3600, "hours")):
        if seconds >= 2 * size:
            return f"{seconds / size:.1f} {unit}"
    return f"{seconds / 60:.1f} min"


def turnaround(session, request):
    """From receipt to the final decision, over every claim on this side of the desk."""
    claims = session.execute(
        select(
            EvalJob.created_at, EvalJob.action, EvalJob.result["decision"].as_string()
        ).where(own_side(request), EvalJob.channel != "history")
    ).all()
    final = [claim for claim in claims if decided(claim[1])]
    times = sorted(
        (
            datetime.fromisoformat(action["at"]) - received.replace(tzinfo=timezone.utc)
        ).total_seconds()
        for received, action, _ in final
    )
    # Answering a query overrides nothing. The desk had left that decision to the officer.
    proposed = [action for _, action, proposal in final if proposal != "query"]
    overrode = sum(action["mode"] == "Overrode" for action in proposed)
    return dict(
        waiting=len(claims) - len(final),
        median=span(statistics.median(times)) if times else "—",
        slowest=span(times[-math.ceil(len(times) / 10)]) if times else "—",
        overrides=f"{100 * overrode / len(proposed):.0f}%" if proposed else "—",
        overrode=overrode,
        proposed=len(proposed),
    )


# What the reader says when it could not read a whole bill, or the bill does not add up.
AMOUNT_DOUBTS = {
    UNREADABLE,
    CONTRADICTED,
    "Bill rows could not all be read, so check the total",
    "A later total on the bill is higher",
    "Unmapped item: ",  # a row whose name could not be read at all
}


def amount_confirmed(job):
    """Whether the officer may take the proposed amount as read. The API answer stays as it is."""
    if not job.result or decided(job.action):
        return True
    return bool(
        job.result["fields"].get("total_billed")
        and "total_mismatch" not in job.result["fraud_flags"]
        and not AMOUNT_DOUBTS & set(job.trace["issues"])
        and not any(
            issue.endswith("could not be read") or issue.startswith((AMOUNT, TOTAL))
            for issue in job.trace["issues"]
        )
    )


@router.get("/")
def queue(request: Request):
    with SessionFactory() as session:
        jobs = session.scalars(
            select(EvalJob)
            .where(own_side(request))
            .order_by(EvalJob.created_at.desc())
            .limit(150)
        ).all()
        speed = turnaround(session, request)
    return templates.TemplateResponse(
        request,
        "queue.html",
        dict(
            jobs=jobs,
            decided=decided,
            evaluator=is_evaluator(request),
            refresh=any(j.status in ("queued", "processing") for j in jobs),
            speed=speed,
            waiting=[
                j
                for j in jobs
                if (j.result or j.status == "failed")
                and not j.action
                and j.channel != "history"
            ],
            reading=statistics.median(
                [sum(j.trace["times"].values()) for j in jobs if j.trace] or [0]
            ),
        ),
    )


# The evaluator's login may become widely known, and files stay on the disk.
TRIAL_LIMIT = 200


@router.post("/upload")
def upload(
    request: Request,
    claim: Identifier = Form(),
    policy: Identifier = Form(),
    network: bool | None = Form(None),
    files: list[UploadFile] = File(),
):
    if not 1 <= len(files) <= 50 or sum(f.size or 0 for f in files) > MAX_BATCH:
        raise HTTPException(413, "Select up to 50 files, 64 MiB combined")
    if is_evaluator(request):
        with SessionFactory() as session:
            trials = select(func.count(EvalJob.id)).where(own_side(request))
            if session.scalar(trials) >= TRIAL_LIMIT:
                raise HTTPException(409, "The evaluator desk is full")
    data = []
    for file in files:
        blob = file.file.read(MAX_FILE + 1)
        if not 0 < len(blob) <= MAX_FILE:
            raise HTTPException(413, "Select nonempty files under 12 MiB")
        data.append(blob)
    channel = "trial" if is_evaluator(request) else "desk"
    key = enqueue(claim, policy, network, data, channel)
    return RedirectResponse(f"/review/{key}", 303)


NO_EVIDENCE = "I couldn't find evidence for that in this claim."
# Words that ask about the money as a whole and name no expense.
ABOUT_MONEY = chat.words(
    "why amount money rupees deducted deduction reduced reduction cut less lower low small "
    "smaller biggest largest main most more not only full fully paid pay paying payable "
    "payout payment being been please explain reason got get difference between than billed "
    "you your our actual total invoice sum can could would should"
)


def answer(job, question):
    """Return a grounded observation or abstain. No cross-claim index."""
    text = question.lower()
    trace = job.trace
    if re.search(r"quer|reject|decision|propos|approv|calculat|comput", text):
        proposal, _ = chat.evidence(trace, job.result)[0]
        flags = [flag.replace("_", " ") for flag in job.result["fraud_flags"]]
        return dict(text=proposal, sources=[], quotes=flags + trace["issues"])
    reduced = re.search(r"\bwhy\b|deduct|reduc|payable|payout|\bpaid\b", text)
    if reduced or "billed" in text:
        cuts = [line for line in trace["lines"] if line["payable"] < line["amount"]]
        asked = chat.words(question)
        named = [(asked & chat.words(line["label"]), line) for line in trace["lines"]]
        # "Attendant charge" is on two rows of some bills. The closest name wins.
        named = [
            (len(shared), -len(chat.words(line["label"])), -number, line)
            for number, (shared, line) in enumerate(named)
            if shared
        ]
        # "Why was 4,200 deducted?" names a line by its money.
        figures = chat.numbers(question)
        for line in trace["lines"]:
            cut = line["amount"] - line["payable"]
            if cut and chat.numbers(f"{cut:.2f}") <= figures:
                named = [(1, 0, 0, line)]
        if named:
            line = max(named, key=lambda match: match[:3])[3]
            return dict(
                source=line,
                text=f"{line['label']} · billed {rupees(line['amount'])}, payable {rupees(line['payable'])}. {line['reason']} · §{', '.join(line['codes'])}",
            )
        # "Why was physiotherapy cut?" must not be answered with the room rent.
        known = set().union(*(chat.words(fact) for fact, _ in chat.evidence(trace, job.result)))
        if asked - ABOUT_MONEY - known:
            return dict(text=NO_EVIDENCE)
        if cuts and re.search(r"\bwhy\b|deduct|reduc|\bless|\blow", text):
            largest = max(cuts, key=lambda line: line["amount"] - line["payable"])
            return dict(
                source=largest,
                text=f"Largest deduction · {largest['label']} fell from {rupees(largest['amount'])} to {rupees(largest['payable'])}. {largest['reason']} · §{', '.join(largest['codes'])}",
            )
        if reduced:
            return dict(text=chat.evidence(trace, job.result)[0][0])
    if "total" in text or "billed" in text:
        for doc in trace["docs"]:
            if "total" in doc:
                return dict(
                    source=doc["total"],
                    text=f"Printed ₹{doc['total']['amount']:,.2f}. This invoice's rows add up to ₹{sum(l['amount'] for l in doc['lines']):,.2f}.",
                )
    if found := chat.search(trace, job.result, chat.words(question)):
        text, where = found
        return dict(text=text, sources=[dict(where, text="Open")] if where else [])
    return dict(text=NO_EVIDENCE)


# "Why was nursing reduced, and did the patient have surgery?" is two questions.
NEXT_QUESTION = re.compile(
    r"\?\s+(?=\w)|[,;]?\s+and\s+(?=(?:why|what|when|where|who|which|how|is|are|was|were|did|does|has)\b)",
    re.I,
)


def answer_each(job, question):
    """Without the model, answer each question by itself, so none is left out in silence."""
    parts = NEXT_QUESTION.split(question)
    # In "What was nursing and why was it cut?" the second part needs the first.
    leaning = re.search(r"\b(?:it|its|that|this|they|them|those|these)\b", question, re.I)
    if len(parts) == 1 or leaning:
        return answer(job, question)
    replies = [answer(job, part) for part in parts]
    sources, quotes = [], []
    for number, reply in enumerate(replies, 1):
        found = [reply["source"]] if "source" in reply else reply.get("sources", [])
        sources += [dict(source, text=f"Open {number}") for source in found]
        quotes += reply.get("quotes", [])
    text = " ".join(f"{number}. {reply['text']}" for number, reply in enumerate(replies, 1))
    return dict(text=text, sources=sources, quotes=quotes)


def reply_to(job, question):
    """Chat sees one claim. "Why was the other one rejected?" must not be answered with this
    proposal, so a claim or policy number that is not printed in this claim is refused."""
    named = re.findall(r"\b(?!rs|inr)[a-z]+[-_/]?\d{3,}|\bclaim \d{3,}", question.lower())
    facts = " ".join(fact for fact, _ in chat.evidence(job.trace, job.result))
    known = re.sub(r"[^a-z0-9]", "", f"{job.claim_id} {job.policy_number} {facts}".lower())
    named = [re.sub(r"[^a-z0-9]", "", name.removeprefix("claim ")) for name in named]
    if any(name not in known for name in named):
        return dict(text=f"I can only answer about {job.claim_id}. Open the other claim to ask")
    return chat.grounded(job.trace, job.result, question) or answer_each(job, question)


def open_query(job):
    """A query the core has not seen may still get its outcome. The rest is final."""
    return (
        job.action and job.action["decision"] == "query" and job.sync == "Not sent"
    )


def rules_for(job):
    return rules_on(job.result["fields"].get("admission_date")) if job.result else RULEBOOKS[0]


def may_set_network(job):
    """The API names the network itself. For our own uploads an officer may, until the claim
    is decided, and only where the rules of its date ask for it."""
    ours = job.channel in ("desk", "trial") and job.status == "ready" and not job.action
    return bool(ours and rules_for(job).outside)


def detail(request, key, question=""):
    with SessionFactory() as session:
        job = get_job(session, request, key)
        events = session.scalars(
            select(Event).where(Event.job == key).order_by(Event.id)
        ).all()
        # Link the claim that used this invoice first, so both open in one click.
        named = re.search(
            r"already claimed under (.+)", "\n".join((job.trace or {}).get("notes", []))
        )
        earlier = (
            named
            and session.scalars(
                select(EvalJob)
                .where(
                    EvalJob.claim_id == named[1],
                    EvalJob.status == "ready",
                    own_side(request),
                )
                .order_by(EvalJob.created_at)
            ).first()
        )
    return templates.TemplateResponse(
        request,
        "review.html",
        dict(
            job=job,
            t=job.trace,
            r=job.result,
            events=events,
            earlier=earlier,
            refresh=job.status in ("queued", "processing") or job.sync == "Pending",
            question=question,
            reply=reply_to(job, question) if question and job.trace else None,
            follow_up=open_query(job),
            confirmed=amount_confirmed(job),
            final=job.action if decided(job.action) else None,
            set_network=may_set_network(job),
            outside=rules_for(job).outside,
            # Read by an older build, so its proposal does not know the rules of its date.
            outdated=job.trace
            and not job.action
            and job.trace.get("rulebook", RULEBOOKS[0].name) != rules_for(job).name,
            writes=config.SOAP_WRITES and job.channel != "eval",
            hook_only=config.SOAP_WRITES and job.channel == "eval",
        ),
    )


@router.get("/review/{key}")
def review(request: Request, key: str):
    return detail(request, key)


@router.post("/review/{key}/ask")
def ask(request: Request, key: str, question: str = Form(min_length=1, max_length=180)):
    return detail(request, key, question)


@router.get("/review/{key}/page/{page}")
def page_image(request: Request, key: str, page: int, row: int = -1):
    with SessionFactory() as session:
        job = get_job(session, request, key)
        if not job.trace or not 0 <= page < len(job.trace["docs"]):
            raise HTTPException(404)
        doc = job.trace["docs"][page]
    with Image.open(config.STATE / job.id / f"{page}.jpg") as original:
        image = original.convert("RGB")
    if 0 <= row < len(doc["rows"]):
        box = doc["rows"][row]
        y = box["y"]
        ImageDraw.Draw(image, "RGBA").rectangle(
            (8, y - 6, image.width - 8, y + box["h"] + 6),
            fill=(255, 202, 23, 82),
            outline=(205, 132, 0, 255),
            width=3,
        )
    out = io.BytesIO()
    image.save(out, "JPEG", quality=90)
    return Response(out.getvalue(), media_type="image/jpeg")


@router.post("/review/{key}/network")
def set_network(request: Request, key: str, in_network: bool = Form()):
    """Record whether the hospital is in the network and work the claim out again."""
    with SessionFactory.begin() as session:
        job = get_job(session, request, key)
        if not may_set_network(job):
            raise HTTPException(409, "The network of this claim cannot be changed")
        hospital = job.trace.get("hospital")
        again = dict(
            network=in_network,
            network_known=True,
            status="queued",
            attempts=0,
            progress="Queued",
            result=None,
            trace=None,
        )
        # Checked again as it is written, because another officer may just have decided.
        changed = session.execute(
            update(EvalJob)
            .where(EvalJob.id == key, EvalJob.status == "ready", EvalJob.action.is_(None))
            .values(again)
        )
        if not changed.rowcount:
            raise HTTPException(409, "Already reviewed")
        if hospital:
            known = dict(side=side(job.channel), name=hospital_key(hospital))
            session.merge(Hospital(**known, in_network=in_network))
        where = "in the network" if in_network else "outside the network"
        log(session, job, f"Set {hospital or 'the hospital'} {where}", request.state.officer)
    return RedirectResponse(f"/review/{key}", 303)


@router.post("/review/{key}/action")
def action(
    request: Request,
    key: str,
    decision: Decision = Form(),
    amount: int = Form(ge=0),
    reason: str = Form(min_length=3, max_length=500),
    replaces: str = Form(""),
):
    with SessionFactory.begin() as session:
        job = get_job(session, request, key)
        earlier = job.action
        # The form names the query it answers, so a stale page or second click cannot.
        answers = open_query(job) and replaces == earlier["request_id"]
        if job.status != "ready" or (earlier and not answers):
            raise HTTPException(409, "Review already saved or analysis incomplete")
        billed = job.result["fields"]["total_billed"] or 0
        proposal = (job.result["decision"], job.result["payable_amount"])
        accepted = (decision, amount) == proposal
        # An approval leaves out 5.1 items. Paying one as well is an officer's override.
        excluded = sum(
            line["amount"] for line in job.trace["lines"] if line["codes"] == ["5.1"]
        )
        consistent = accepted or {
            "reject": not amount,
            "approve": 0 < amount in (billed - excluded, billed),
            "partial": 0 < amount < billed,
            "query": amount <= billed,
        }.get(decision)
        if len(reason.strip()) < 3:
            raise HTTPException(422, "Give a reason of at least three letters")
        if not consistent:
            raise HTTPException(
                422,
                f"This bill is {rupees(billed)}. Approve pays it with or without §5.1 items, "
                "partial pays less, reject pays ₹0 and a query cannot hold more than the bill",
            )
        mode = "Accepted" if accepted else "Overrode"
        change = dict(
            adjustment=amount - job.result["payable_amount"],
            decision=decision,
            amount=amount,
            reason=reason.strip(),
            mode=mode,
            officer=request.state.officer,
            at=datetime.now(timezone.utc).isoformat(),
            request_id=new_job_id(),
        )
        # Checked again as it is written, so only one of two officers can save.
        unchanged = [EvalJob.action.is_(None)]
        if earlier:
            change["earlier"] = earlier
            unchanged = [
                EvalJob.action["request_id"].as_string() == replaces,
                EvalJob.sync == "Not sent",
            ]
        changed = session.execute(
            update(EvalJob).where(EvalJob.id == key, *unchanged).values(action=change)
        )
        if not changed.rowcount:
            raise HTTPException(409, "Already reviewed")
        if decision in ("approve", "partial"):
            job.bills = job.bills or job.trace.get("held_bills", [])
            flag_copies(session, job, set(job.bills), paid=True)
        log(
            session,
            job,
            ("Answered the query · " if earlier else "")
            + f"{mode} proposal · {decision} · {rupees(amount)} · {reason.strip()}",
            request.state.officer,
        )
    return RedirectResponse(f"/review/{key}#action", 303)


@router.post("/review/{key}/sync")
def sync(request: Request, key: str):
    with SessionFactory.begin() as session:
        job = get_job(session, request, key)
        if (
            not config.SOAP_WRITES
            or job.channel == "eval"
            or not job.action
            or job.sync not in ("Not sent", "Check status")
        ):
            raise HTTPException(409, "Core push unavailable")
        # The same claim uploaded twice makes two reviews, and the core would record both.
        # After a query, the hospital's answer comes in a new upload, so that one may follow.
        other = aliased(EvalJob)
        decided = select(other.id).where(
            other.claim_id == job.claim_id,
            other.id != key,
            other.sync != "Not sent",
            other.action["decision"].as_string() != "query",
        )
        if session.scalar(decided):
            raise HTTPException(409, "Another review of this claim was already sent")
        # Checked in the same statement that sends, so simultaneous clicks cannot pass.
        sent = select(func.count(other.id)).where(other.sync != "Not sent")
        changed = session.execute(
            update(EvalJob)
            .where(
                EvalJob.id == key,
                EvalJob.sync == job.sync,
                ~decided.exists(),
                (EvalJob.sync == "Check status")
                | (sent.scalar_subquery() < config.SOAP_WRITE_LIMIT),
            )
            .values(sync="Pending")
        )
        if not changed.rowcount:
            raise HTTPException(409, "Core write limit reached or already sent")
        log(session, job, "Requested core sync", request.state.officer)
    return RedirectResponse(f"/review/{key}#action", 303)
