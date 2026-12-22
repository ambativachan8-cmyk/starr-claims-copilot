import os
import tempfile
from pathlib import Path

root = Path(tempfile.mkdtemp(prefix="starr-tests-"))
os.environ.update(
    STARR_STATE=str(root),
    DATABASE_URL="sqlite:///" + (root / "test.db").as_posix(),
    EVAL_HOOK_ENABLED="true",
    WORKER_POLL_SECONDS="0.03",
    RETRY_WAIT_SECONDS="0",
    SOAP_WRITES="false",
    LLM_ENABLED="false",
    PUBLIC_BASE_URL="",
    OFFICER_PASSWORD="",
    LOCAL_FIXTURES="",
)
