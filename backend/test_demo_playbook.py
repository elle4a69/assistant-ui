"""Tests for Rachel's 9-stage Demo Walkthrough Playbook and 1-hop chat_stream interception."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.core.database as core_db
import backend.main as main
import backend.routes.ui_agent as ui_agent_routes
from backend.core.database import Base, get_db
from backend.models.domain import ArrivalSession, CalendarEvent, UiAgentToolRun
from backend.services.demo_playbook_service import (
    DEMO_PLAYBOOK_PATH,
    get_demo_playbook_index,
    get_demo_playbook_stage,
    load_demo_playbook,
    render_demo_mind_map_for_prompt,
)
from backend.services.demo_sandbox_service import (
    DEMO_BOOKING_1_ID,
    DEMO_SESSION_1_ID,
    VALID_DEMO_SANDBOX_ACTIONS,
)
from backend.services.diagnostic_service import REGISTERED_UI_AGENT_TOOLS

EXPECTED_STAGE_ORDER = [
    "intro_and_roles",
    "availability_hours",
    "new_booking",
    "client_arrival_and_mutes",
    "overlap_bird_in_the_hand",
    "pending_questions",
    "end_of_booking",
    "daily_tally",
    "reset_and_wrapup",
]

VALID_USER_ROUTES = frozenset({"/bookings", "/arrivals", "/tally", "/availability", "/assistant"})


@pytest.fixture
def playbook_env(monkeypatch, tmp_path):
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
    ui_agent_routes._SESSION_HISTORIES.clear()

    admin_client = TestClient(main.app)
    assert (
        admin_client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "super-secret-admin"},
        ).status_code
        == 200
    )
    assert (
        admin_client.post(
            "/api/settings/user-app",
            json={
                "userEnabled": True,
                "userUsername": "tori",
                "userPassword": "tori-password-123",
            },
        ).status_code
        == 200
    )

    user_client = TestClient(main.app)
    assert (
        user_client.post(
            "/api/auth/login",
            json={"username": "tori", "password": "tori-password-123"},
        ).status_code
        == 200
    )

    yield user_client, TestingSession
    ui_agent_routes._SESSION_HISTORIES.clear()
    main.app.dependency_overrides.clear()


def _parse_sse_events(text: str) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    for block in text.split("\n\n"):
        block = block.strip()
        if block.startswith("data: "):
            events.append(json.loads(block[6:]))
    return events


def test_playbook_structure_order_routes_and_sandbox_action_coverage():
    playbook = load_demo_playbook()
    assert playbook["version"]
    assert isinstance(playbook["persona_rules"], dict)

    stages = playbook["stages"]
    mind_map = playbook["mind_map"]
    assert len(stages) == 9
    assert len(mind_map) == 9

    # Ordered IDs and valid next_stage_id chain
    actual_ids = [s["id"] for s in stages]
    assert actual_ids == EXPECTED_STAGE_ORDER
    assert [m["id"] for m in mind_map] == EXPECTED_STAGE_ORDER

    covered_sandbox_actions = set()
    for idx, stage in enumerate(stages):
        assert stage["order"] == idx + 1
        assert mind_map[idx]["order"] == idx + 1
        expected_next = EXPECTED_STAGE_ORDER[idx + 1] if idx < len(stages) - 1 else None
        assert stage["next_stage_id"] == expected_next
        assert mind_map[idx]["next_stage_id"] == expected_next

        # Valid user route
        assert stage["target_route"] in VALID_USER_ROUTES
        assert mind_map[idx]["target_route"] == stage["target_route"]

        # Valid demo_sandbox_action when non-null
        action = stage["demo_sandbox_action"]
        assert mind_map[idx]["demo_sandbox_action"] == action
        if action is not None:
            assert action in VALID_DEMO_SANDBOX_ACTIONS
            covered_sandbox_actions.add(action)

        # Spoken script concise (< 1,200 chars) so GPT-Live audio never truncates
        assert isinstance(stage["spoken_script"], str) and stage["spoken_script"].strip()
        assert len(stage["spoken_script"]) < 1200

    # All 6 Programmable Demo Sandbox actions are covered end-to-end
    assert covered_sandbox_actions == set(VALID_DEMO_SANDBOX_ACTIONS)

    # Stage 1 starts from a clean slate (reset_demo) and does NOT re-introduce Rachel
    stage1 = stages[0]
    assert stage1["id"] == "intro_and_roles"
    assert stage1["demo_sandbox_action"] == "reset_demo"
    assert mind_map[0]["demo_sandbox_action"] == "reset_demo"
    assert not stage1["spoken_script"].strip().lower().startswith("hey tori, i'm rachel")
    assert "hey tori, i'm rachel" not in stage1["spoken_script"].lower()
    assert "do not re-introduce yourself" in ui_agent_routes.USER_SYSTEM_PROMPT.lower()

    # Stages 1-8 end with a brief "Any questions..." check-in and never ask to move to the next section
    forbidden_prompts = (
        "do you want me to do the next section",
        "ready for the next part",
        "ready to ",
        "want to see",
        "want me to ",
    )
    for stage in stages[:8]:
        script_lower = stage["spoken_script"].strip().lower()
        checkin_lower = stage["check_in_prompt"].strip().lower()
        assert "any questions" in script_lower, f"Stage {stage['id']} missing 'Any questions' check-in"
        assert "any questions" in checkin_lower, f"Stage {stage['id']} check_in_prompt missing 'Any questions'"
        for phrase in forbidden_prompts:
            assert phrase not in script_lower, f"Stage {stage['id']} contains forbidden prompt '{phrase}'"
            assert phrase not in checkin_lower, f"Stage {stage['id']} check_in_prompt contains forbidden prompt '{phrase}'"


def test_playbook_contains_zero_explicit_service_names():
    raw_text = DEMO_PLAYBOOK_PATH.read_text(encoding="utf-8")
    # Explicit regex check
    assert ui_agent_routes._EXPLICIT_SERVICE_TERMS_RE.search(raw_text) is None
    # Voice sanitizer must be a complete no-op on every stage spoken_script
    playbook = load_demo_playbook()
    for stage in playbook["stages"]:
        script = stage["spoken_script"]
        assert ui_agent_routes.sanitize_voice_text(script) == script


def test_playbook_loader_resolution_and_fail_closed_behavior(tmp_path):
    # Index resolution
    idx = get_demo_playbook_stage("index")
    assert idx["stage_count"] == 9
    assert len(idx["mind_map"]) == 9
    assert idx == get_demo_playbook_index()

    # Exact ID and numeric string resolution
    s1_by_id = get_demo_playbook_stage("intro_and_roles")
    s1_by_num = get_demo_playbook_stage("1")
    assert s1_by_id["id"] == "intro_and_roles"
    assert s1_by_num["id"] == "intro_and_roles"
    assert "persona_rules" in s1_by_id

    s6_by_num = get_demo_playbook_stage("6")
    assert s6_by_num["id"] == "pending_questions"
    assert s6_by_num["optional_click_ref"] == "assistant-tab-questions"
    assert s6_by_num["demo_sandbox_action"] == "simulate_question"

    # Unknown or empty stages fail closed with ValueError
    with pytest.raises(ValueError):
        get_demo_playbook_stage("")
    with pytest.raises(ValueError):
        get_demo_playbook_stage("nonexistent_stage")
    with pytest.raises(ValueError):
        get_demo_playbook_stage("99")

    # Missing or corrupt playbook file fails closed with RuntimeError
    with pytest.raises(RuntimeError):
        load_demo_playbook(tmp_path / "missing_playbook.json")
    bad_file = tmp_path / "corrupt_playbook.json"
    bad_file.write_text("{invalid-json", encoding="utf-8")
    with pytest.raises(RuntimeError):
        load_demo_playbook(bad_file)


def test_prompts_and_tool_registry_include_mind_map_and_remove_stale_tour_button():
    assert "get_demo_walkthrough_script" in REGISTERED_UI_AGENT_TOOLS

    mind_map_block = render_demo_mind_map_for_prompt()
    for stage_id in EXPECTED_STAGE_ORDER:
        assert stage_id in mind_map_block

    # USER_SYSTEM_PROMPT includes mind-map index and has zero stale tour references
    assert "INTERACTIVE DEMO WALKTHROUGH MIND MAP" in ui_agent_routes.USER_SYSTEM_PROMPT
    assert "get_demo_walkthrough_script" in ui_agent_routes.USER_SYSTEM_PROMPT
    assert "/availability" in ui_agent_routes.USER_SYSTEM_PROMPT
    assert "Demo Controls" in ui_agent_routes.USER_SYSTEM_PROMPT
    assert "Start Full Guided Voice Tour" not in ui_agent_routes.USER_SYSTEM_PROMPT
    assert "/bookings?tab=availability" not in ui_agent_routes.USER_SYSTEM_PROMPT

    # USER_VOICE_INSTRUCTIONS includes walkthrough follow-up delegation cue, mandates delegation, and stays lean
    assert "skip to bird in the hand" in ui_agent_routes.USER_VOICE_INSTRUCTIONS.lower()
    assert "reset demo" in ui_agent_routes.USER_VOICE_INSTRUCTIONS.lower()
    assert "Start Full Guided Voice Tour" not in ui_agent_routes.USER_VOICE_INSTRUCTIONS
    user_voice = ui_agent_routes.build_voice_instructions("user")
    assert len(user_voice) < 2000
    assert "session.delegation.created" in user_voice
    assert "APP KNOWLEDGE (v" not in user_voice
    assert "INTERACTIVE DEMO WALKTHROUGH MIND MAP" not in user_voice

    # Knowledge file also has zero stale button or route references
    knowledge_raw = ui_agent_routes.APP_KNOWLEDGE_PATH.read_text(encoding="utf-8")
    assert "Start Full Guided Voice Tour" not in knowledge_raw
    assert "/bookings?tab=availability" not in knowledge_raw


def test_chat_stream_intercepts_get_demo_walkthrough_script_single_hop(playbook_env, monkeypatch):
    user_client, TestingSession = playbook_env
    monkeypatch.setattr(ui_agent_routes, "_get_openai_api_key", lambda: "sk-test-playbook-hop")

    captured_calls: List[Dict[str, Any]] = []
    responses = [
        # Hop 0: request grounded script for stage 3 (new_booking)
        json.dumps(
            {
                "say": "",
                "actions": [{"type": "get_demo_walkthrough_script", "stage": "new_booking"}],
                "continue": False,
            }
        ),
        # Hop 1: emit final spoken response + demo_sandbox_action + navigate (plus a stray recursive call to verify stripping)
        json.dumps(
            {
                "say": "I just dropped a demo booking onto today's schedule — Sam for a 1-hour appointment at $300. Ready to see Sam arrive next?",
                "actions": [
                    {"type": "get_demo_walkthrough_script", "stage": "client_arrival_and_mutes"},
                    {"type": "demo_sandbox_action", "action": "simulate_booking"},
                    {"type": "navigate", "path": "/bookings"},
                ],
                "continue": False,
            }
        ),
    ]

    class _FakeStream:
        def __init__(self, text: str):
            self._chunks = [
                SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text))])
            ]

        def __aiter__(self):
            return self

        async def __anext__(self):
            if not self._chunks:
                raise StopAsyncIteration
            return self._chunks.pop(0)

    class _FakeCompletions:
        async def create(self, **kwargs):
            captured_calls.append(kwargs)
            idx = len(captured_calls) - 1
            return _FakeStream(responses[idx])

    class _FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=_FakeCompletions())

    monkeypatch.setattr(ui_agent_routes, "AsyncOpenAI", _FakeAsyncOpenAI)

    resp = user_client.post(
        "/api/ui-agent/chat/stream",
        json={
            "session_id": "demo-playbook-hop-1",
            "message": "Show me how a new booking comes in",
            "source": "voice",
            "page_state": {"path": "/assistant", "elements": []},
        },
    )
    assert resp.status_code == 200

    # Exactly 2 LLM calls (hop 0 + 1 follow-up hop, no recursion)
    assert len(captured_calls) == 2
    followup_user_msg = captured_calls[1]["messages"][-1]["content"]
    assert "TOOL RESULT (get_demo_walkthrough_script)" in followup_user_msg
    assert '"id": "new_booking"' in followup_user_msg
    assert '"demo_sandbox_action": "simulate_booking"' in followup_user_msg

    events = _parse_sse_events(resp.text)
    deltas = "".join(ev["text"] for ev in events if ev.get("type") == "delta")
    results = [ev for ev in events if ev.get("type") == "result"]
    assert len(results) == 1
    res = results[0]

    assert "Sam" in res["say"]
    assert "$300" in res["say"]
    assert deltas == res["say"]
    assert res["continue"] is False
    assert res["next_demo_stage"] == "client_arrival_and_mutes"
    # Both get_demo_walkthrough_script (including stray hop-1 one) and demo_sandbox_action are stripped;
    # simulate_booking appends a 2000ms wait so the 1.8s chime finishes before Rachel speaks.
    assert res["actions"] == [
        {"type": "navigate", "path": "/bookings"},
        {"type": "wait", "ms": 2000},
    ]

    # Verify simulate_booking actually executed in DB and both tool runs were logged
    db = TestingSession()
    try:
        booking = db.query(CalendarEvent).filter(CalendarEvent.id == DEMO_BOOKING_1_ID).first()
        session = db.query(ArrivalSession).filter(ArrivalSession.id == DEMO_SESSION_1_ID).first()
        assert booking is not None
        assert booking.status == "scheduled"
        assert session is not None

        runs = db.query(UiAgentToolRun).order_by(UiAgentToolRun.id.asc()).all()
        by_tool = {r.tool_name: r.status for r in runs}
        assert by_tool.get("get_demo_walkthrough_script") == "ok"
        assert by_tool.get("demo_sandbox_action") == "ok"
        assert by_tool.get("voice_reasoning_turn") == "ok"
    finally:
        db.close()


def test_chat_stream_invalid_playbook_stage_returns_error_payload_and_logs_error(
    playbook_env, monkeypatch
):
    user_client, TestingSession = playbook_env
    monkeypatch.setattr(ui_agent_routes, "_get_openai_api_key", lambda: "sk-test-playbook-err")

    captured_calls: List[Dict[str, Any]] = []
    responses = [
        json.dumps(
            {
                "say": "",
                "actions": [{"type": "get_demo_walkthrough_script", "stage": "bogus_stage"}],
                "continue": False,
            }
        ),
        json.dumps(
            {
                "say": "Sorry Tori, I couldn't find that walkthrough stage — want to start from the beginning?",
                "actions": [],
                "continue": False,
            }
        ),
    ]

    class _FakeStream:
        def __init__(self, text: str):
            self._chunks = [
                SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text))])
            ]

        def __aiter__(self):
            return self

        async def __anext__(self):
            if not self._chunks:
                raise StopAsyncIteration
            return self._chunks.pop(0)

    class _FakeCompletions:
        async def create(self, **kwargs):
            captured_calls.append(kwargs)
            return _FakeStream(responses[len(captured_calls) - 1])

    class _FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=_FakeCompletions())

    monkeypatch.setattr(ui_agent_routes, "AsyncOpenAI", _FakeAsyncOpenAI)

    resp = user_client.post(
        "/api/ui-agent/chat/stream",
        json={
            "session_id": "demo-playbook-err-1",
            "message": "Run bogus stage",
            "source": "assistant_page",
            "page_state": {"path": "/assistant", "elements": []},
        },
    )
    assert resp.status_code == 200
    assert len(captured_calls) == 2
    followup_user_msg = captured_calls[1]["messages"][-1]["content"]
    assert '"ok": false' in followup_user_msg
    assert "Unknown demo playbook stage" in followup_user_msg

    db = TestingSession()
    try:
        err_run = (
            db.query(UiAgentToolRun)
            .filter(UiAgentToolRun.tool_name == "get_demo_walkthrough_script")
            .order_by(UiAgentToolRun.id.desc())
            .first()
        )
        assert err_run is not None
        assert err_run.status == "error"
        assert err_run.error_code == "ValueError"
    finally:
        db.close()


def test_chat_stream_final_stage_returns_null_next_demo_stage_and_no_siren_wait(
    playbook_env, monkeypatch
):
    user_client, _TestingSession = playbook_env
    monkeypatch.setattr(ui_agent_routes, "_get_openai_api_key", lambda: "sk-test-playbook-final")

    captured_calls: List[Dict[str, Any]] = []
    responses = [
        json.dumps(
            {
                "say": "",
                "actions": [{"type": "get_demo_walkthrough_script", "stage": "reset_and_wrapup"}],
                "continue": False,
            }
        ),
        json.dumps(
            {
                "say": "All clean! I just wiped every demo item right back to zero.",
                "actions": [
                    {"type": "demo_sandbox_action", "action": "reset_demo"},
                    {"type": "navigate", "path": "/bookings"},
                ],
                "continue": False,
            }
        ),
    ]

    class _FakeStream:
        def __init__(self, text: str):
            self._chunks = [
                SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text))])
            ]

        def __aiter__(self):
            return self

        async def __anext__(self):
            if not self._chunks:
                raise StopAsyncIteration
            return self._chunks.pop(0)

    class _FakeCompletions:
        async def create(self, **kwargs):
            captured_calls.append(kwargs)
            return _FakeStream(responses[len(captured_calls) - 1])

    class _FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=_FakeCompletions())

    monkeypatch.setattr(ui_agent_routes, "AsyncOpenAI", _FakeAsyncOpenAI)

    resp = user_client.post(
        "/api/ui-agent/chat/stream",
        json={
            "session_id": "demo-playbook-final-1",
            "message": "Continue the demo walkthrough to stage reset_and_wrapup.",
            "source": "voice",
            "page_state": {"path": "/tally", "elements": []},
        },
    )
    assert resp.status_code == 200
    events = _parse_sse_events(resp.text)
    results = [ev for ev in events if ev.get("type") == "result"]
    assert len(results) == 1
    res = results[0]
    assert "next_demo_stage" in res
    assert res["next_demo_stage"] is None
    assert res["actions"] == [{"type": "navigate", "path": "/bookings"}]
