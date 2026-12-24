"""The client's change request for 2027 (M7), with every amount worked out by hand.

SMART pays 1% of the sum insured, ₹5,000 here, for a room and takes 10% from age 61. SENIOR
takes 20% from everybody. FAMILY takes nothing."""

import sqlite3

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.schema import CreateTable

from app import config, database, worker
from app.combine import combine, hospital_name
from app.database import SessionFactory
from app.extract import parse_date, read_value
from app.main import app
from app.models import EvalJob, Hospital
from app.rulebook import rules_on
from app.rules import adjudicate
from scripts.sample_policy import policy
from tests.test_rules import MEMBER, documents
from tests.test_service_round8 import DECISION, add, job, people  # noqa: F401

WARD = "Room rent 2 4,000.00 8,000.00\nNursing 2,000.00\nPharmacy 10,000.00\n"
BED = "Day care bed 1 9,000.00 9,000.00\nNursing 1,000.00\nPharmacy 10,000.00\n"


def papers(first, last, treatment="Diagnosis: Pneumonia", lines=WARD, age=61):
    total = sum(float(row.split()[-1].replace(",", "")) for row in lines.splitlines())
    dates = f"Date of admission: {first}\nDate of discharge: {last}\n"
    who = f"Example Person\nAge: {age}\n"
    summary = f"City Care Hospital\nDISCHARGE SUMMARY\nName: {who}{dates}{treatment}"
    bill = f"City Care Hospital\nFINAL BILL\nBill No: Z9\nPatient: {who}{dates}Particulars Amount\n"
    return documents(f"{bill}{lines}TOTAL {total:,.2f}", summary)


def claim(docs, plan="FAMILY", in_network=True, changes=(), **member):
    member = MEMBER | dict(Plan=plan) | member
    wording = policy(plan, changes)
    result, trace = adjudicate(combine(docs, member, {}), member, wording, None, in_network)
    assert sum(line["payable"] for line in trace["lines"]) == result["payable_amount"]
    assert set(trace["needed"]) <= set(trace["policy"]["clauses"])
    return result, trace


def outcome(*args, **kwargs):
    result, _ = claim(*args, **kwargs)
    return result["decision"], result["payable_amount"], result["claim_type"]


# The cut-off


@pytest.mark.parametrize(
    "first, last, payable",
    [
        ("2026-12-31", "2027-01-02", 16000),  # 20,000 less 20%, though it ends in 2027
        ("2027-01-01", "2027-01-03", 14000),  # less 30%
        ("2028-02-01", "2028-02-03", 14000),
    ],
)
def test_the_admission_date_alone_picks_the_rules(first, last, payable):
    docs = papers(first, last, age=62 if first > "2028" else 61)
    assert outcome(docs, "SENIOR", False) == ("partial", payable, "inpatient")


def test_a_claim_without_a_date_keeps_the_old_rules_and_goes_to_an_officer():
    assert rules_on(None).name == "2026"
    docs = papers("not legible", "not legible")
    assert outcome(docs, "SENIOR", False)[0] == "query"


# The co-pay outside the network


def test_the_clients_example():
    lines = "Room rent 3 4,000.00 12,000.00\nSurgeon fees 26,000.00\nPharmacy 12,000.00\n"
    result, trace = claim(papers("2027-01-04", "2027-01-07", lines=lines), "SENIOR", False)
    assert (result["decision"], result["payable_amount"]) == ("partial", 35000)
    step = trace["steps"][0]
    assert (step["before"], step["after"]) == ("₹50,000", "₹35,000")
    assert step["label"] == (
        "Co-pay 30%: 20% of the plan and 15% outside the network, held to 30%"
    )
    assert trace["lines"][0]["codes"] == ["2.1", "6.1", "2027.2"]


@pytest.mark.parametrize(
    "plan, born, in_network, payable",
    [
        ("FAMILY", "1965-06-15", True, 20000),
        ("FAMILY", "1965-06-15", False, 17000),
        ("SMART", "1965-06-15", False, 15000),  # 61 years: 10% and 15%
        ("SMART", "1966-01-04", False, 15000),  # turned 61 the day before
        ("SMART", "1966-01-06", False, 17000),  # still 60: 15% alone
        ("SMART", "1965-06-15", True, 18000),
        ("SENIOR", "1965-06-15", True, 16000),
        ("SENIOR", "1965-06-15", False, 14000),
    ],
)
def test_it_adds_to_the_co_pay_of_the_plan(plan, born, in_network, payable):
    docs = papers("2027-01-05", "2027-01-07", age=60 if born == "1966-01-06" else 61)
    assert outcome(docs, plan, in_network, DateOfBirth=born)[1] == payable


def test_it_comes_after_the_room_cut_and_the_excluded_items():
    # Room 5,000 of 10,000 a day halves the nursing too: 10,000 + 1,000 + 5,000, no gloves.
    lines = "Room rent 2 10,000.00 20,000.00\nNursing 2,000.00\nPharmacy 5,000.00\nGloves 400.00\n"
    docs = papers("2027-01-05", "2027-01-07", lines=lines)
    assert outcome(docs, "SMART", False)[1] == 12000  # 16,000 less 25%


def test_the_ceiling_never_lowers_what_the_plan_alone_asks():
    changed = {"6.1": "A co-payment of 40% applies to every admissible claim, after all other "
               "deductions and sub-limits."}
    docs = papers("2027-01-05", "2027-01-07")
    assert outcome(docs, "SENIOR", False, changed)[1] == 12000
    assert outcome(docs, "SENIOR", True, changed)[1] == 12000


def test_an_unknown_network_is_a_question_with_both_amounts():
    result, trace = claim(papers("2027-01-05", "2027-01-07"), "SMART", None)
    assert (result["decision"], result["payable_amount"]) == ("query", 18000)
    assert trace["issues"] == [
        "Set whether City Care Hospital is in the network. In the network pays ₹18,000, the "
        "amount shown. Outside pays ₹15,000"
    ]
    # Before 2027 nothing depends on it, so nobody is asked.
    assert outcome(papers("2026-12-05", "2026-12-07"), "SMART", None)[0] == "partial"


# Day care


@pytest.mark.parametrize(
    "words, kind",
    [
        ("Procedure: Haemodialysis, day care", "daycare"),
        ("DAY-CARE procedure: Tonsillectomy", "daycare"),
        ("Type of admission: Daycare\nProcedure: Chemotherapy", "daycare"),
        ("IP No: 1234 Type: Day Care\nProcedure: Colonoscopy", "daycare"),
        ("Procedure: Haemodialysis", "inpatient"),
        ("Not a day care case. Procedure: Haemodialysis", "inpatient"),
        ("Day care: No\nProcedure: Haemodialysis", "inpatient"),
    ],
)
def test_the_summary_may_say_day_care(words, kind):
    docs = papers("2027-01-05", "2027-01-06", f"Diagnosis: As below\n{words}", BED)
    decision, payable, found = outcome(docs)
    # The bed is above the ₹6,000 limit: 6,000 + 667 + 10,000 for an inpatient.
    assert (payable, found) == ((20000, kind) if kind == "daycare" else (16667, kind))


def test_the_words_count_on_the_summary_only():
    docs = papers("2027-01-05", "2027-01-06", "Diagnosis: Dengue fever", BED)
    assert outcome(docs)[2] == "inpatient"


@pytest.mark.parametrize(
    "day, expected",
    [
        ("2027-01-01", ("approve", 20000, "daycare")),
        ("2026-12-31", ("query", 16667, "inpatient")),  # the old rules ask an officer
    ],
)
def test_the_same_date_is_day_care_from_2027(day, expected):
    assert outcome(papers(day, day, "Diagnosis: Kidney failure\nProcedure: Dialysis", BED)) == expected


@pytest.mark.parametrize(
    "treatment",
    [
        "Diagnosis: Cataract\nProcedure: Phacoemulsification with IOL",
        "Diagnosis: CKD\nProcedure: Hemodialysis",
        "Diagnosis: Lymphoma\nProcedure: Chemo cycle 3",
        "Diagnosis: Renal calculus\nProcedure: ESWL",
        "Diagnosis: Chronic tonsillitis\nProcedure: Adenotonsillectomy",
        "Diagnosis: Gastritis\nProcedure: Upper GI endoscopy",
    ],
)
def test_every_listed_treatment_is_settled(treatment):
    assert outcome(papers("2027-01-05", "2027-01-05", treatment, BED)) == ("approve", 20000, "daycare")


def test_a_treatment_off_the_list_goes_to_an_officer():
    result, trace = claim(papers("2027-01-05", "2027-01-05", "Diagnosis: Dengue fever", BED))
    assert (result["decision"], result["claim_type"]) == ("query", "daycare")
    assert trace["issues"] == ["Check clause 2027.1: no treatment on the day-care list is named"]


def test_other_deductions_still_apply_to_day_care():
    cataract = "Diagnosis: Cataract, right eye\nProcedure: Phacoemulsification, right eye"
    lines = "Surgeon fees 30,000.00\nImplant lens 15,000.00\nGloves 500.00\n"
    docs = papers("2027-01-05", "2027-01-05", cataract, lines)
    assert outcome(docs, "SENIOR", False) == ("partial", 21000, "daycare")  # 30,000 less 30%
    assert outcome(docs, "SENIOR", True) == ("partial", 24000, "daycare")
    # Cover began 23 months earlier, so the 24-month wait of clause 3.2 is not over.
    assert outcome(docs, FirstPolicyStartDate="2025-02-05") == ("reject", 0, "daycare")


def test_a_long_stay_called_day_care_is_checked_only_when_it_changes_the_money():
    treatment = "Diagnosis: CKD\nProcedure: Dialysis in the day care unit"
    dear = "Room rent 3 9,000.00 27,000.00\nPharmacy 5,000.00\n"
    result, trace = claim(papers("2027-01-05", "2027-01-08", treatment, dear))
    assert result["decision"] == "query" and "Check the claim type" in trace["issues"][0]
    modest = dear.replace("9,000.00 27,000.00", "4,000.00 12,000.00")
    assert outcome(papers("2027-01-05", "2027-01-08", treatment, modest))[0] == "approve"
    # One misread date must not lift the room limit from a stay of three days.
    assert outcome(papers("2027-01-05", "2027-01-05", treatment, dear))[0] == "query"


def test_the_type_is_in_the_reason_and_on_every_line():
    _, trace = claim(papers("2027-01-05", "2027-01-05", "Diagnosis: CKD\nProcedure: Dialysis", BED))
    assert trace["why"] == "Day-care claim. Every covered expense is paid in full"
    assert trace["lines"][0]["reason"] == "Covered day-care expense, without a room limit"
    assert all(line["codes"] == ["2.1", "2027.1"] for line in trace["lines"])


@pytest.mark.parametrize("name", ["Dialysis charges", "Day care charges", "Procedure charges"])
def test_a_charge_for_the_treatment_itself_is_known(name):
    lines = f"{name} 12,000.00\nPharmacy 3,000.00\n"
    treatment = "Diagnosis: CKD\nProcedure: Dialysis"
    assert outcome(papers("2027-01-05", "2027-01-05", treatment, lines))[:2] == ("approve", 15000)
    assert outcome(papers("2027-01-05", "2027-01-07", treatment, lines))[0] == "query"


# Reading


def test_a_short_year_is_the_coming_one_and_a_birth_year_is_not():
    assert parse_date("05/01/27") == "2027-01-05"
    assert parse_date("05-Jan-65") == "1965-01-05"
    assert read_value("dob", "05/01/27") == "1927-01-05"


def test_the_hospital_comes_from_the_letterhead():
    assert hospital_name(papers("2027-01-05", "2027-01-05")) == "City Care Hospital"
    assert hospital_name(documents("FINAL BILL\nBill No: Z9\nHospital Road, Pune\nTOTAL 9.00")) is None


# The desk, the test hook and the claims already in the queue


def waiting_claim(**fields):
    docs = papers("2027-01-05", "2027-01-07")
    result, trace = claim(docs, "SMART", None)
    trace |= dict(docs=docs, times={})
    return add(result=result, trace=trace, network_known=False, **fields)


def test_an_officer_sets_the_network_once_for_the_hospital(people):  # noqa: F811
    officer, evaluator = people
    key = waiting_claim()
    page = officer.get(f"/review/{key}").text
    assert "Network not known" in page and "Is City Care Hospital in Starr" in page
    form = dict(in_network="false")
    assert officer.post(f"/review/{key}/network", data=form).status_code == 303
    again = job(key)
    assert (again.status, again.result, again.network, again.network_known) == ("queued", None, False, True)
    assert "Set City Care Hospital outside the network" in officer.get(f"/review/{key}").text
    # The next claim from this hospital need not ask, on this side of the wall only.
    fresh = EvalJob(channel="desk", network_known=False)
    assert worker.network_of(fresh, "CITY CARE  HOSPITAL") is False
    assert worker.network_of(fresh, "Another Hospital") is None
    assert worker.network_of(fresh, None) is None
    assert worker.network_of(EvalJob(channel="trial", network_known=False), "City Care Hospital") is None


def test_the_network_is_fixed_once_decided_and_for_api_claims(people):  # noqa: F811
    officer, _ = people
    form = dict(in_network="true")
    for key in (waiting_claim(action=DECISION | dict(mode="Accepted", at="2026-12-24T00:00:00+00:00")), waiting_claim(channel="eval"), add()):
        assert officer.post(f"/review/{key}/network", data=form).status_code == 409
        assert job(key).status == "ready"
    with SessionFactory() as session:
        assert session.query(Hospital).filter_by(name="citycarehospital", in_network=True).count() == 0


@pytest.mark.parametrize("sent, known, network", [("", False, True), ("true", True, True), ("false", True, False)])
def test_the_upload_form_may_leave_the_network_open(people, sent, known, network):  # noqa: F811
    files = [("files", ("a.pdf", b"scan"))]
    form = dict(claim=f"N{sent}", policy="P", network=sent)
    key = people[0].post("/upload", data=form, files=files).headers["location"].split("/")[-1]
    assert (job(key).network_known, job(key).network) == (known, network)


def test_the_hook_gains_the_claim_type_and_nothing_else():
    old = add(channel="eval")
    with SessionFactory.begin() as session:
        saved = session.get(EvalJob, old)
        saved.result = {k: v for k, v in saved.result.items() if k != "claim_type"}
    answer = TestClient(app).get(f"/api/eval/claims/{old}").json()
    assert set(answer) == {"status", "result"}
    # A result saved before the change was an inpatient claim, and is still served.
    assert answer["result"].pop("claim_type") == "inpatient"
    assert set(answer["result"]) == {"decision", "payable_amount", "fields", "fraud_flags"}
    assert set(answer["result"]["fields"]) == {
        "patient_name", "admission_date", "discharge_date", "diagnosis", "total_billed"
    }


def test_a_proposal_from_an_older_build_says_so(people):  # noqa: F811
    officer, _ = people
    docs = papers("2027-01-05", "2027-01-07")
    result, trace = claim(docs, "SMART")
    trace |= dict(docs=docs, times={})
    for name in ("rulebook", "network", "hospital"):
        del trace[name]
    del result["claim_type"]
    page = officer.get(f"/review/{add(result=result, trace=trace)}").text
    assert "Older rules" in page and "Inpatient claim" in page
    # A claim of 2026 read by that build is still right.
    assert "Older rules" not in officer.get(f"/review/{add()}").text


def test_an_older_database_keeps_its_queue(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as old:
        for table in database.Base.metadata.sorted_tables:
            if table.name != "hospitals":
                made = str(CreateTable(table).compile(database.engine))
                old.execute("\n".join(r for r in made.splitlines() if "network_known" not in r))
        columns = "id,fingerprint,progress,bills,sync,channel,claim_id,policy_number,file_urls,network,status,attempts,created_at,updated_at"
        row = ("a", "a", "Queued", "[]", "Not sent", "eval", "C", "P", '["u"]', 0, "queued", 0)
        insert = f"INSERT INTO eval_jobs ({columns}) VALUES ({','.join('?' * 14)})"
        old.execute(insert, (*row, "2026-12-24 00:00:00", "2026-12-24 00:00:00"))
    engine = database.create_engine(f"sqlite:///{path.as_posix()}")
    monkeypatch.setattr(database, "engine", engine)
    database.create_tables()
    database.create_tables()  # a second start changes nothing
    with database.sessionmaker(bind=engine)() as session:
        kept = session.get(EvalJob, "a")
        assert (kept.status, kept.network, kept.network_known) == ("queued", False, True)
        assert session.query(Hospital).count() == 0
    with sqlite3.connect(path) as old:
        # The older build can still add its claims, so going back is safe.
        old.execute(insert, ("b", "b", *row[2:], "2026-12-24 00:00:00", "2026-12-24 00:00:00"))
    engine.dispose()


def test_a_released_build_uses_the_flag_the_hook_sends(monkeypatch):
    seen = []

    def analyze(blobs, lookup, prior, save_image, progress, in_network):
        seen.append(in_network("Any Hospital"))
        raise ValueError("No readable page")

    monkeypatch.setattr(worker, "analyze", analyze)
    monkeypatch.setattr(config, "EVAL_HOOK_ENABLED", True)
    client = TestClient(app)
    for number, flag in enumerate((dict(network=False), dict(network=True), {})):
        body = dict(claim_id=f"H{number}", policy_number="P", files=["https://example.org/a"])
        assert client.post("/api/eval/claims", json=body | flag).status_code == 200
        worker.run_one_job()
    assert seen == [False, True, True]
