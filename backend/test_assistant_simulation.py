"""Test suite for the 1-Click Full Assistant Simulation Runner.

Verifies:
1. `POST /api/admin/assistant-simulation/run` as `user` returns HTTP 403.
2. `POST /api/admin/assistant-simulation/run` as `admin` executes all 6 core
   operational scenarios end-to-end inside an isolated in-memory SQLite sandbox,
   returns `overallPassed=True` (6/6), mutates ZERO production DB rows, and
   cleanly restores all adapters on `appointment_workflow_service` and
   `booking_service`.
3. Unconfigured `openai_client` fails closed with HTTP 503.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.core.clients as core_clients
import backend.core.database as core_db
import backend.main as main
import backend.services.appointment_workflow_service as wf_svc
import backend.services.booking_service as booking_svc
from backend.core.database import Base, get_db
from backend.models.domain import CalendarEvent, Message, Thread
from backend.services.user_service import save_user_app_config


class _SimTestOpenAIResponses:
    """Isolated pytest OpenAI test double for deterministic simulation verification."""

    def __init__(self) -> None:
        self.call_count = 0

    def create(self, **kwargs):
        self.call_count += 1
        inp = kwargs.get("input") or []
        sys_msg = ""
        user_msg = ""
        for item in inp:
            role = item.get("role") if isinstance(item, dict) else getattr(item, "role", "")
            content = item.get("content") if isinstance(item, dict) else getattr(item, "content", "")
            if role == "system":
                sys_msg = str(content)
            elif role == "user":
                user_msg = str(content)

        # 1. Staff enquiry JSON prompt (handle_user_enquiry_message)
        if "You are Tori's Appointment Assistant" in sys_msg:
            payload = json.loads(user_msg)
            staff_msg = str(payload.get("staffMessage") or "").lower()
            bookings = payload.get("bookings") or []
            if "michael" in staff_msg and "something's come up" in staff_msg:
                target_id = next((b["bookingId"] for b in bookings if "michael" in str(b.get("clientName", "")).lower()), "sim-6a")
                return SimpleNamespace(
                    output_text=json.dumps({
                        "reply": "I've cancelled Michael's appointment and sent him a message letting him know something came up.",
                        "action": {
                            "type": "cancel_booking",
                            "bookingId": target_id,
                            "notifyClient": True,
                            "note": "Something has come up and I'll get back to him when I can.",
                        },
                    })
                )
            if "lucas" in staff_msg:
                target_id = next((b["bookingId"] for b in bookings if "lucas" in str(b.get("clientName", "")).lower()), "sim-6b")
                # Emit send_followup to prove deterministic cooldown guard blocks it!
                return SimpleNamespace(
                    output_text=json.dumps({
                        "reply": "Sending a quick ETA follow-up to Lucas.",
                        "action": {
                            "type": "send_followup",
                            "bookingId": target_id,
                            "notifyClient": True,
                            "note": "Checking ETA",
                        },
                    })
                )
            return SimpleNamespace(output_text=json.dumps({"reply": "All clear.", "action": None}))

        # 2. Client reply analysis JSON prompt (handle_client_workflow_reply)
        if "analyze a client's SMS reply" in sys_msg:
            if "Latest client SMS: Running 10 mins late" in user_msg:
                return SimpleNamespace(
                    output_text=json.dumps({
                        "intent": "running_late",
                        "eta_minutes_from_now": 10,
                        "requested_start_iso": "2026-12-10T14:10:00+11:00",
                        "summary_for_staff": "Alex is running 10 mins late (2:10 PM).",
                        "reply_to_client": "No worries at all! I've shifted you to 2:10pm, see you soon.",
                    })
                )
            if "Latest client SMS: Stuck in traffic, 25 mins late" in user_msg:
                return SimpleNamespace(
                    output_text=json.dumps({
                        "intent": "running_late",
                        "eta_minutes_from_now": 25,
                        "requested_start_iso": "2026-12-10T14:25:00+11:00",
                        "summary_for_staff": "Liam is stuck in traffic, 25 mins late (2:25 PM).",
                        "reply_to_client": "All good! I've moved you to 2:25pm, drive safe.",
                    })
                )
            if "Latest client SMS: Running 20 mins late myself" in user_msg:
                return SimpleNamespace(
                    output_text=json.dumps({
                        "intent": "running_late",
                        "eta_minutes_from_now": None,
                        "requested_start_iso": "2026-12-10T14:50:00+11:00",
                        "summary_for_staff": "Noah is running 20 mins late (2:50 PM).",
                        "reply_to_client": "No stress at all! I've moved your booking to 2:50pm, see you then.",
                    })
                )
            if "Latest client SMS: Running 30 mins late" in user_msg:
                return SimpleNamespace(
                    output_text=json.dumps({
                        "intent": "running_late",
                        "eta_minutes_from_now": 30,
                        "requested_start_iso": "2026-12-10T14:30:00+11:00",
                        "summary_for_staff": "Ethan is running 30 mins late (2:30 PM).",
                        "reply_to_client": "No worries, I've shifted you to 2:30pm.",
                    })
                )
            if "Latest client SMS: I'm on time, leaving now" in user_msg:
                return SimpleNamespace(
                    output_text=json.dumps({
                        "intent": "on_time",
                        "eta_minutes_from_now": None,
                        "requested_start_iso": None,
                        "summary_for_staff": "Chloe confirmed she is on time and leaving now.",
                        "reply_to_client": "Thanks for letting me know!",
                    })
                )
            if "Latest client SMS: Yeah 2:45 is fine" in user_msg:
                return SimpleNamespace(
                    output_text=json.dumps({
                        "intent": "accept_pushback",
                        "eta_minutes_from_now": None,
                        "requested_start_iso": "2026-12-10T14:45:00+11:00",
                        "summary_for_staff": "Chloe accepted 2:45 PM.",
                        "reply_to_client": "Thanks so much! I've updated your booking to 2:45pm, see you then.",
                    })
                )
            if "Latest client SMS: 9pm" in user_msg and "tomorrow around 9" in user_msg:
                return SimpleNamespace(
                    output_text=json.dumps({
                        "intent": "reschedule",
                        "eta_minutes_from_now": None,
                        "requested_start_iso": "2026-12-11T21:00:00+11:00",
                        "summary_for_staff": "Jordan confirmed tomorrow at 9:00 PM.",
                        "reply_to_client": "Locked in for tomorrow at 9pm! See you then.",
                    })
                )

        # 3. Free-text Tori SMS generation prompts (ripple Phase 1 ETA check, Phase 2 pushback, cancellation)
        if "pushing their" in sys_msg.lower() or "pushback" in user_msg.lower():
            return SimpleNamespace(
                output_text="Hey! Would you mind pushing our 2:30pm back by 15 mins to 2:45pm today? Let me know if that suits!"
            )
        if "cancel" in sys_msg.lower() or "apolog" in sys_msg.lower() or "something's come up" in user_msg.lower() or "something has come up" in user_msg.lower():
            return SimpleNamespace(
                output_text="Hey Michael, I'm so sorry but something has come up and I need to cancel today's appointment. I'll get back to you as soon as I can!"
            )
        return SimpleNamespace(
            output_text="Hey! Just checking how you're tracking time-wise for your booking today?"
        )


class _SimTestOpenAIClient:
    def __init__(self) -> None:
        self.responses = _SimTestOpenAIResponses()


@pytest.fixture
def sim_env(monkeypatch, tmp_path):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(core_db, "engine", engine)
    monkeypatch.setattr(core_db, "SessionLocal", TestingSession)
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "SessionLocal", TestingSession)
    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "USER_APP_CONFIG_PATH", str(tmp_path / "user_app_config.json"))
    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "super-secret-admin")

    save_user_app_config({
        "userEnabled": True,
        "userUsername": "staffuser",
        "userPassword": "staff-password-123",
        "appointmentWorkflowEnabled": True,
    })

    # Seed one sentinel production booking to verify zero production DB writes
    db = TestingSession()
    prod_thread = Thread(
        id="prod-sentinel-thr",
        customer_phone="+61400000999",
        sms_account_key="primary",
        state="active",
        sla_due_at=datetime.utcnow() + timedelta(hours=2),
        auto_reply_enabled=True,
    )
    prod_booking = CalendarEvent(
        id="prod-sentinel-bk",
        summary="Sentinel Client - 30min",
        start_time=datetime(2026, 12, 15, 10, 0, 0),
        end_time=datetime(2026, 12, 15, 10, 30, 0),
        status="scheduled",
        customer_phone="+61400000999",
        thread_id=prod_thread.id,
        sms_account_key="primary",
    )
    db.add(prod_thread)
    db.add(prod_booking)
    db.commit()
    db.close()

    yield TestingSession
    main.app.dependency_overrides.clear()


def test_simulation_route_forbids_user_role(sim_env):
    client = TestClient(main.app)
    login = client.post(
        "/api/auth/login",
        json={"username": "staffuser", "password": "staff-password-123"},
    )
    assert login.status_code == 200
    assert login.json()["role"] == "user"

    resp = client.post("/api/admin/assistant-simulation/run")
    assert resp.status_code == 403


def test_simulation_route_fails_closed_when_openai_unconfigured(sim_env, monkeypatch):
    monkeypatch.setattr(main, "openai_client", None)
    monkeypatch.setattr(core_clients, "openai_client", None)
    monkeypatch.setattr(wf_svc, "openai_client", None)

    client = TestClient(main.app)
    login = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "super-secret-admin"},
    )
    assert login.status_code == 200
    assert login.json()["role"] == "admin"

    resp = client.post("/api/admin/assistant-simulation/run")
    assert resp.status_code == 503
    assert "OpenAI is not configured" in resp.json().get("detail", "")


def test_simulation_route_admin_runs_all_6_scenarios_in_isolated_sandbox(sim_env, monkeypatch):
    TestingSession = sim_env
    stub_ai = _SimTestOpenAIClient()
    monkeypatch.setattr(main, "openai_client", stub_ai)
    monkeypatch.setattr(core_clients, "openai_client", stub_ai)
    monkeypatch.setattr(wf_svc, "openai_client", stub_ai)

    # Capture original adapter references before running simulation
    orig_mm = wf_svc.mobilemessage_service
    orig_cal = wf_svc.calendar_service
    orig_pub = wf_svc.publish_user_event
    orig_clr = wf_svc._clear_booking_reminder_marker
    orig_cfg = wf_svc.load_user_app_config
    orig_avail = wf_svc.load_availability_config
    orig_hours = wf_svc.load_working_hours
    orig_wf_dyn = wf_svc._dyn
    orig_bk_dyn = booking_svc._dyn

    client = TestClient(main.app)
    login = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "super-secret-admin"},
    )
    assert login.status_code == 200
    assert login.json()["role"] == "admin"

    resp = client.post("/api/admin/assistant-simulation/run")
    assert resp.status_code == 200
    data = resp.json()

    assert data["ok"] is True
    assert data["totalCount"] == 6
    assert data["passedCount"] == 6, json.dumps(data["scenarios"], indent=2)
    assert data["overallPassed"] is True
    assert isinstance(data["durationMs"], int)
    assert stub_ai.responses.call_count > 0

    scenario_ids = [s["id"] for s in data["scenarios"]]
    assert scenario_ids == [
        "bird_in_hand_buffer",
        "bird_in_hand_ripple_late",
        "bird_in_hand_ripple_ontime",
        "multi_turn_date_memory",
        "silent_noshow_autocancel",
        "tori_cancel_cooldown_and_admin_pause",
    ]
    for scenario in data["scenarios"]:
        assert scenario["passed"] is True
        assert len(scenario["checks"]) >= 2
        assert len(scenario["transcript"]) >= 1

    # Verify ZERO production DB rows were added or mutated
    db = TestingSession()
    try:
        bookings = db.query(CalendarEvent).all()
        assert len(bookings) == 1
        assert bookings[0].id == "prod-sentinel-bk"
        assert bookings[0].status == "scheduled"
        assert db.query(Thread).count() == 1
        assert db.query(Message).count() == 0
    finally:
        db.close()

    # Verify all sandbox adapters were restored cleanly
    assert wf_svc.mobilemessage_service is orig_mm
    assert wf_svc.calendar_service is orig_cal
    assert wf_svc.publish_user_event is orig_pub
    assert wf_svc._clear_booking_reminder_marker is orig_clr
    assert wf_svc.load_user_app_config is orig_cfg
    assert wf_svc.load_availability_config is orig_avail
    assert wf_svc.load_working_hours is orig_hours
    assert wf_svc._dyn is orig_wf_dyn
    assert booking_svc._dyn is orig_bk_dyn
