from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from tracepilot.domain.models import (
    EvidenceRef,
    InvestigationInput,
    QueryBudget,
    RunStatus,
    TimeRange,
    can_transition,
)


def test_scope_and_invalid_requests():
    data = InvestigationInput(target_service="ad", symptom_summary="synthetic")
    assert data.time_range.end - data.time_range.start == timedelta(minutes=30)
    assert data.time_range.end.tzinfo == UTC
    with pytest.raises(ValidationError):
        InvestigationInput(target_service="other", symptom_summary="synthetic")
    with pytest.raises(ValidationError):
        InvestigationInput.model_validate(
            {"target_service": "ad", "symptom_summary": "x", "project_scope": "other"}
        )
    with pytest.raises(ValidationError):
        TimeRange(start=datetime(2026, 1, 1), end=datetime.now(UTC))
    with pytest.raises(ValidationError):
        TimeRange(start=datetime.now(UTC) - timedelta(hours=7), end=datetime.now(UTC))
    with pytest.raises(ValidationError):
        QueryBudget(traces=51)


def test_state_machine_and_reference():
    assert can_transition(RunStatus.QUEUED, RunStatus.RUNNING)
    assert can_transition(RunStatus.RUNNING, RunStatus.QUEUED)
    assert not can_transition(RunStatus.SUCCEEDED, RunStatus.RUNNING)
    evidence_id = uuid4()
    assert (
        EvidenceRef(evidence_id=evidence_id, source="fixture", reference_id="sample").evidence_id
        == evidence_id
    )


@pytest.mark.parametrize("summary", ["   ", chr(0), chr(0xD800)])
def test_rejects_non_database_text(summary):
    with pytest.raises(ValidationError):
        InvestigationInput(target_service="ad", symptom_summary=summary)


@pytest.mark.parametrize("start,end", [(1000, 2000), ("1000", "2000")])
def test_rejects_implicit_numeric_timezone(start, end):
    with pytest.raises(ValidationError):
        TimeRange.model_validate({"start": start, "end": end})
