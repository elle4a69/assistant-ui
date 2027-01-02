"""Closed-loop deterministic validation adjudication and incident tests."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.core.database import Base
from backend.models import SupportTicket, Thread, ValidationIncident
from backend.routes.operations import get_support_ticket, list_support_tickets
from backend.services.validation_adjudication_service import (
    ValidationRejection,
    call_adjudicator,
    finalize_adjudications,
    validate_and_adjudicate_candidate,
)


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    session.add(Thread(
        id="validation-thread",
        customer_phone="+61412345678",
        sms_account_key="primary",
        state="auto-reply",
        sla_due_at=datetime.utcnow() + timedelta(hours=1),
    ))
    session.commit()
    return session


def _run(db, *, validate, adjudicate, redraft=lambda candidate, _instruction: candidate, candidate="Candidate response"):
    return validate_and_adjudicate_candidate(
        db,
        ai_client=SimpleNamespace(),
        thread_id="validation-thread",
        account_key="primary",
        source_message_id="source-message",
        candidate=candidate,
        context=[{"role": "customer", "text": "Are you free tomorrow?", "at": "2027-01-01T10:00:00"}],
        supporting_data={"live_calendar_lookup_succeeded": True},
        validate=validate,
        redraft=redraft,
        adjudicate=adjudicate,
    )


def test_validator_pass_bypasses_adjudication_and_persistence():
    db = _db()
    called = []
    result = _run(
        db,
        validate=lambda _candidate: None,
        adjudicate=lambda *_args, **_kwargs: called.append(True),
    )
    assert result.candidate == "Candidate response"
    assert called == []
    assert db.query(ValidationIncident).count() == 0
    assert db.query(SupportTicket).count() == 0


def test_independent_adjudicator_call_is_tool_free_and_structured(monkeypatch):
    calls = []

    class Responses:
        def create(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(output_text=json.dumps({
                "decision": "authorize",
                "reasoning": "The validator matched quoted historical text only.",
                "correction_instructions": "",
            }))

    monkeypatch.setenv("OPENAI_VALIDATION_ADJUDICATOR_MODEL", "independent-test-model")
    decision = call_adjudicator(
        SimpleNamespace(responses=Responses()),
        candidate="That wording was quoted, not asserted.",
        rejection=ValidationRejection("claim_validator", "Possible unsupported claim", {"fresh": True}),
        context=[],
        supporting_data={},
    )
    assert decision["decision"] == "authorize"
    assert calls[0]["model"] == "independent-test-model"
    assert calls[0]["store"] is False
    assert calls[0]["text"]["format"]["type"] == "json_schema"
    assert "tools" not in calls[0]


def test_false_positive_authorization_records_incident_and_ticket():
    db = _db()
    rejection = ValidationRejection("tone_validator", "Possible false positive", {"max_length": 160})
    result = _run(
        db,
        validate=lambda _candidate: rejection,
        adjudicate=lambda *_args, **_kwargs: {
            "decision": "authorize", "reasoning": "The candidate is within the configured limit.",
            "correction_instructions": "",
        },
    )
    assert result.candidate == "Candidate response"
    incident = db.get(ValidationIncident, result.incidents[0])
    ticket = db.get(SupportTicket, result.tickets[0])
    assert incident.outcome == "authorized"
    assert incident.support_ticket_id == ticket.id
    assert ticket.source == "validation_adjudicator"
    assert "false positive" in ticket.resolution_summary


def test_persisted_evidence_redacts_customer_and_secret_values():
    db = _db()
    rejection = ValidationRejection("tone_validator", "Contact test@example.com using token=secret-value", {})
    result = _run(
        db,
        candidate="Call 0412 345 678 or email test@example.com; token=secret-value",
        validate=lambda _candidate: rejection,
        adjudicate=lambda *_args, **_kwargs: {
            "decision": "authorize", "reasoning": "False positive.", "correction_instructions": "",
        },
    )
    persisted = db.get(ValidationIncident, result.incidents[0])
    ticket = db.get(SupportTicket, result.tickets[0])
    combined = f"{persisted.evidence} {persisted.rejection_reason} {ticket.evidence}"
    assert "0412 345 678" not in combined
    assert "test@example.com" not in combined
    assert "secret-value" not in combined


def test_rejection_correction_then_successful_revalidation():
    db = _db()
    rejection = ValidationRejection("confirmation_validator", "Asked for confirmation", {})
    result = _run(
        db,
        validate=lambda candidate: rejection if candidate == "Candidate response" else None,
        adjudicate=lambda *_args, **_kwargs: {
            "decision": "reject", "reasoning": "It asks the customer twice.",
            "correction_instructions": "Remove the extra confirmation request.",
        },
        redraft=lambda _candidate, _instruction: "All good, see you tomorrow.",
    )
    assert result.candidate == "All good, see you tomorrow."
    incident = db.get(ValidationIncident, result.incidents[0])
    assert incident.outcome == "corrected_and_validated"
    assert "Remove the extra" in (incident.correction_instructions or "")


def test_repeated_failure_is_bounded_and_terminates_safely():
    db = _db()
    rejection = ValidationRejection("persistent_validator", "Still invalid", {})
    calls = []

    def adjudicate(*_args, **_kwargs):
        calls.append(True)
        return {
            "decision": "reject", "reasoning": "The issue remains.",
            "correction_instructions": "Try again without the invalid claim.",
        }

    result = _run(db, validate=lambda _candidate: rejection, adjudicate=adjudicate)
    assert result.candidate is None
    assert result.terminal_reason == "attempt_limit_reached"
    assert len(calls) == 2
    assert db.query(ValidationIncident).count() == 2
    assert db.query(SupportTicket).count() == 2


def test_adjudicator_failure_falls_back_safely_with_visible_ticket():
    db = _db()
    rejection = ValidationRejection("calendar_validator", "Unsupported claim", {"fresh": False}, critical=True)

    def unavailable(*_args, **_kwargs):
        raise TimeoutError("adjudicator unavailable")

    result = _run(db, validate=lambda _candidate: rejection, adjudicate=unavailable)
    assert result.candidate is None
    assert result.terminal_reason == "adjudicator_failed"
    incident = db.get(ValidationIncident, result.incidents[0])
    assert incident.outcome == "adjudicator_failed"

    listing = list_support_tickets(limit=50, db=db)
    assert result.tickets[0] in {item["id"] for item in listing["tickets"]}
    detail = get_support_ticket(result.tickets[0], db=db)["ticket"]
    assert detail["source"] == "validation_adjudicator"
    assert "failed safely" in detail["resolutionSummary"]
    assert json.loads(detail["evidence"])["incident_id"] == incident.id


def test_critical_restriction_cannot_be_authorized_and_final_outcome_is_recorded():
    db = _db()
    rejection = ValidationRejection("calendar_freshness_validator", "No fresh lookup", {}, critical=True)
    decisions = []

    def authorize(*_args, **_kwargs):
        decisions.append(True)
        return {"decision": "authorize", "reasoning": "Looks plausible.", "correction_instructions": ""}

    result = _run(db, validate=lambda _candidate: rejection, adjudicate=authorize)
    assert result.candidate is None
    assert len(decisions) == 2
    finalize_adjudications(db, result.incidents, result.tickets, "not delivered: critical safety restriction")
    db.commit()
    assert all("final=not delivered" in row.outcome for row in db.query(ValidationIncident).all())
    assert all("Final outcome: not delivered" in row.resolution_summary for row in db.query(SupportTicket).all())
