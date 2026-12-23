"""The organisers' automated test hook.

POST /api/eval/claims          -> stores the claim as a queued job, returns its status_url
GET  /api/eval/claims/{job_id} -> current status, and the result once ready

The POST returns at once; the slow work (download, read pages, adjudicate) happens
in the background worker. That keeps the endpoint fast even when the model is slow.
"""

from fastapi import APIRouter, HTTPException, Request

from app import config
from app.database import SessionFactory
from app.models import EvalJob
from app.jobs import enqueue
from app.schemas import EvalClaimAccepted, EvalClaimRequest, EvalClaimStatus

router = APIRouter(prefix="/api/eval")


def require_hook_enabled() -> None:
    # When the flag is off the hook behaves as if it does not exist.
    if not config.EVAL_HOOK_ENABLED:
        raise HTTPException(status_code=404, detail="Not found")


def build_status_url(request: Request, job_id: str) -> str:
    base_url = config.PUBLIC_BASE_URL or str(request.base_url).rstrip("/")
    return f"{base_url}/api/eval/claims/{job_id}"


# Fifty links of the longest length we accept fit in this many times over.
@router.post("/claims", response_model=EvalClaimAccepted, max_body_size=1024 * 1024)
def submit_claim(
    claim_request: EvalClaimRequest, request: Request
) -> EvalClaimAccepted:
    require_hook_enabled()
    job_id = enqueue(**claim_request.model_dump())
    return EvalClaimAccepted(status_url=build_status_url(request, job_id))


@router.get(
    "/claims/{job_id}",
    response_model=EvalClaimStatus,
    response_model_exclude_none=False,
)
def get_claim_status(job_id: str) -> EvalClaimStatus:
    require_hook_enabled()
    with SessionFactory() as session:
        job = session.get(EvalJob, job_id)
        # An officer's own upload is not public, even to someone who has its review link.
        if job is None or job.channel != "eval":
            raise HTTPException(status_code=404, detail="Unknown job id")
        return EvalClaimStatus(status=job.status, result=job.result)
