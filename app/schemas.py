"""Request and response shapes for the test hook.

The field names and enum values are copied exactly from the organisers' brief.
Literal types make FastAPI/Pydantic reject anything else, so a typo in our own
code fails loudly in tests instead of silently costing points.
"""

from typing import Literal

from pydantic import BaseModel, Field, StringConstraints
from typing import Annotated

Identifier = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=64,
        pattern=r"^[a-zA-Z0-9._/-]+$",
    ),
]

ClaimType = Literal["inpatient", "daycare"]
JobStatus = Literal["queued", "processing", "ready", "failed"]
Decision = Literal["approve", "partial", "reject", "query"]
FraudFlag = Literal[
    "duplicate_bill", "impossible_dates", "total_mismatch", "name_age_mismatch"
]


class EvalClaimRequest(BaseModel):
    claim_id: Identifier
    policy_number: Identifier
    files: list[
        Annotated[str, StringConstraints(max_length=4096, pattern=r"^https?://")]
    ] = Field(min_length=1, max_length=50)
    network: bool = True


class EvalClaimAccepted(BaseModel):
    status_url: str


class ExtractedFields(BaseModel):
    patient_name: str | None = None
    admission_date: str | None = None  # ISO date, YYYY-MM-DD
    discharge_date: str | None = None
    diagnosis: str | None = None
    total_billed: float | None = None


class ClaimResult(BaseModel):
    decision: Decision
    payable_amount: float
    fields: ExtractedFields
    fraud_flags: list[FraudFlag] = []
    # Added for 2027. A result saved before that has none, and those were all inpatient.
    claim_type: ClaimType = "inpatient"


class EvalClaimStatus(BaseModel):
    status: JobStatus
    result: ClaimResult | None = None
