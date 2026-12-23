"""Each test pins a fault of the service that was reproduced on 23 Dec, round 8."""

import pytest

from app.database import SessionFactory
from app.jobs import enqueue
from app.models import EvalJob


@pytest.mark.parametrize("turn", [1, 2])
def test_every_test_starts_with_no_claims(turn):
    with SessionFactory() as session:
        assert session.query(EvalJob).count() == 0
    enqueue(f"LEFT-BEHIND-{turn}", "P", True, ["https://example.org/a"])
