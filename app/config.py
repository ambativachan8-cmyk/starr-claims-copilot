import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()
STATE = Path(
    os.getenv("STARR_STATE", Path(os.getenv("LOCALAPPDATA", Path.home())) / "StarrDesk")
).resolve()
STATE.mkdir(mode=0o700, exist_ok=True, parents=True)
POLICIES = os.getenv("POLICY_DIR", "../data/policies")
DATABASE_URL = (
    os.getenv("DATABASE_URL") or "sqlite:///" + (STATE / "desk.db").as_posix()
)
EVAL_HOOK_ENABLED = os.getenv("EVAL_HOOK_ENABLED", "false").lower() == "true"
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
MAX_JOB_ATTEMPTS = int(os.getenv("MAX_JOB_ATTEMPTS", "3"))
# Before a second try, then twice this before a third. A rebooting host needs time.
RETRY_WAIT_SECONDS = float(os.getenv("RETRY_WAIT_SECONDS", "5"))
WORKER_POLL_SECONDS = float(os.getenv("WORKER_POLL_SECONDS", "0.5"))
CORE_URL = os.getenv("CORE_URL") or "https://d1zpa9eaxy19y4.cloudfront.net/core"
OFFICER_PASSWORD = os.getenv("OFFICER_PASSWORD", "")
# "asha:secret1,ravi:secret2" gives each officer a login, so the history shows who acted.
OFFICERS = dict(
    pair.split(":", 1) for pair in os.getenv("OFFICERS", "").split(",") if ":" in pair
)
if OFFICER_PASSWORD:
    OFFICERS["officer"] = OFFICER_PASSWORD
# A reviewer's login. This name only ever reaches its own trial claims, never an officer's.
EVALUATOR = "evaluator"
EVALUATOR_PASSWORD = os.getenv("EVALUATOR_PASSWORD", "")
if EVALUATOR_PASSWORD:
    OFFICERS[EVALUATOR] = EVALUATOR_PASSWORD
SOAP_WRITES = os.getenv("SOAP_WRITES", "false").lower() == "true"
# A public desk must not let visitors fill the client's core with test decisions.
SOAP_WRITE_LIMIT = int(os.getenv("SOAP_WRITE_LIMIT") or "25")
LOCAL_FIXTURES = os.getenv("LOCAL_FIXTURES", "") if not PUBLIC_BASE_URL else ""
READER_URL = os.getenv("READER_URL") or "http://127.0.0.1:8091"
LLM_ENABLED = os.getenv("LLM_ENABLED", "false").lower() == "true"
# A hosted reader needs a model name and a key. The local one needs neither.
READER_MODEL = os.getenv("READER_MODEL", "")
READER_KEY = os.getenv("READER_KEY", "")
# On a Google Cloud server, an AWS role to borrow for an hour at a time instead of a key.
READER_ROLE = os.getenv("READER_ROLE", "")
# Where the role is borrowed. Only the server's identity goes there, never claim data.
READER_STS_REGION = os.getenv("READER_STS_REGION") or "ap-south-1"
# Only for a model that can see. It gives doubtful pages a second reading.
VISION_ENABLED = os.getenv("VISION_ENABLED", "false").lower() == "true"
# Rupees per million tokens, so every claim can report what it cost.
READER_INPUT_INR = float(os.getenv("READER_INPUT_INR") or "0")
READER_OUTPUT_INR = float(os.getenv("READER_OUTPUT_INR") or "0")
# The evaluation address is public, so a stranger could spend our credit. 0 means no limit.
READER_DAILY_INR = float(os.getenv("READER_DAILY_INR") or "0")
READER_TOTAL_INR = float(os.getenv("READER_TOTAL_INR") or "0")
