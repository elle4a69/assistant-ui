from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend import main
from backend.core.database import Base, ensure_additive_schema
from backend.models.domain import OperationsAction, OperationsNotification, SupportTicket
from backend.services import business_assistant_service as business
from backend.services import operations_service as ops


MAIN_SHA = "a" * 40
COMMIT_SHA = "b" * 40
COMMIT_SHA_2 = "c" * 40


def _make_session_factory():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    ensure_additive_schema(engine)
    return engine, sessionmaker(autocommit=False, autoflush=False, bind=engine)


def _setup_github_and_oidc(monkeypatch, *, allow_deploy: bool = True):
    dispatched = []

    class FakeGitHub:
        configured = True
        repository = "owner/repo"

        def dispatch_workflow(self, inputs=None):
            dispatched.append(inputs)

        def get_ref(self, ref):
            return {"object": {"sha": MAIN_SHA}}

        def get_branch(self, branch):
            return {"commit": {"sha": COMMIT_SHA}}

        def get_git_commit(self, sha):
            return {"parents": [{"sha": MAIN_SHA}]}

        def compare(self, base, head):
            return {
                "status": "ahead",
                "ahead_by": 1,
                "base_commit": {"sha": MAIN_SHA},
                "head_commit": {"sha": COMMIT_SHA},
                "files": [{"filename": "backend/routes/operations.py", "status": "modified", "additions": 2, "deletions": 1, "changes": 3}],
            }

        def get_workflow_run(self, run_id):
            return {
                "id": run_id,
                "event": "workflow_dispatch",
                "display_title": "Operations Cloud Queue",
                "path": ".github/workflows/operations-code.yml",
                "head_sha": MAIN_SHA,
                "status": "in_progress",
                "html_url": f"https://github.com/owner/repo/actions/runs/{run_id}",
            }

    class FakeVerifier:
        def verify(self, token, audience=None):
            run_id = "9001" if token == "oidc-token-1" else "9002"
            return {
                "repository": "owner/repo",
                "ref": "refs/heads/main",
                "runner_environment": "github-hosted",
                "workflow": "Operations Cloud Coding",
                "workflow_ref": "owner/repo/.github/workflows/operations-code.yml@refs/heads/main",
                "event_name": "workflow_dispatch",
                "sha": MAIN_SHA,
                "workflow_sha": MAIN_SHA,
                "run_id": run_id,
                "run_attempt": "1",
                "jti": f"jti-{token}",
            }

    gh = FakeGitHub()
    verifier = FakeVerifier()
    monkeypatch.setattr(ops, "operations_code_access_available", lambda: True)
    monkeypatch.setattr(ops, "operations_deployment_enabled", lambda: allow_deploy)
    monkeypatch.setattr(ops, "operations_github_client", gh)
    monkeypatch.setattr(ops, "operations_github_oidc_verifier", verifier)
    monkeypatch.setattr(main, "operations_code_access_available", lambda: True)
    monkeypatch.setattr(main, "operations_deployment_enabled", lambda: allow_deploy)
    monkeypatch.setattr(main, "operations_github_client", gh)
    monkeypatch.setattr(main, "operations_github_oidc_verifier", verifier)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-1234567890")
    return dispatched, gh


def _override_db_and_auth(monkeypatch, SessionFactory):
    def _get_db():
        db = SessionFactory()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(main, "SessionLocal", SessionFactory)
    main.app.dependency_overrides[main.get_db] = _get_db
    monkeypatch.setattr(main, "AUTH_PASSWORD", "")

    # These tests use one in-memory SQLite connection (StaticPool).  Starting
    # production background workers would let unrelated worker transactions
    # concurrently reuse that connection and intermittently roll back a task
    # created by the request under test.
    @contextlib.asynccontextmanager
    async def _isolated_lifespan(_app):
        yield

    monkeypatch.setattr(main.app.router, "lifespan_context", _isolated_lifespan)


def test_immediate_dispatch_passes_task_and_kind_inputs(monkeypatch):
    _engine, SessionFactory = _make_session_factory()
    dispatched, _gh = _setup_github_and_oidc(monkeypatch)
    db = SessionFactory()
    try:
        res = ops._operations_start_coding_task(
            db,
            "Fix arrival window",
            "Investigate and fix the arrival window calculation in arrival_service.py.",
            "Pytest passes for arrival window.",
            conflict_key="arrival-window",
        )
        assert res["status"] == "started"
        assert res["worker_requested"] is True
        assert dispatched == [{"task_id": res["task_id"], "kind": "coding"}]
    finally:
        db.close()


def test_parallel_non_conflicting_tasks_and_concurrency_cap(monkeypatch):
    _engine, SessionFactory = _make_session_factory()
    _setup_github_and_oidc(monkeypatch)
    monkeypatch.setenv("OPS_AGENT_MAX_CONCURRENT_TASKS", "2")
    db = SessionFactory()
    try:
        t1 = ops._operations_start_coding_task(
            db, "Task one", "Implement feature one cleanly across backend.", "Tests pass for one.", conflict_key="area-a"
        )
        t2 = ops._operations_start_coding_task(
            db, "Task two", "Implement feature two cleanly across backend.", "Tests pass for two.", conflict_key="area-b"
        )
        # Same conflict key -> already_running (when queue_if_busy=False)
        t_dup = ops._operations_start_coding_task(
            db, "Task dup", "Implement another change in area-a cleanly.", "Tests pass.", conflict_key="area-a"
        )
        # Distinct conflict key at max concurrency (2) -> queued when queue_if_busy=True
        t3 = ops._operations_start_coding_task(
            db, "Task three", "Implement feature three cleanly across backend.", "Tests pass for three.",
            conflict_key="area-c", queue_if_busy=True,
        )
        # Legacy unscoped calls share __default__
        t_def1 = ops._operations_start_coding_task(
            db, "Default one", "Legacy unscoped task one instructions here.", "Tests pass.", queue_if_busy=True
        )
        assert t1["status"] == "started"
        assert t2["status"] == "started"
        assert t_dup["status"] == "already_running"
        assert t_dup["task_id"] == t1["task_id"]
        assert t3["status"] == "queued"
        assert t_def1["status"] == "queued"
    finally:
        db.close()


def test_worker_claim_prioritization_and_single_deployment_lock(monkeypatch):
    _engine, SessionFactory = _make_session_factory()
    _setup_github_and_oidc(monkeypatch)
    db = SessionFactory()
    try:
        t1 = ops._operations_start_coding_task(
            db, "First task", "First coding task instructions with enough detail.", "Tests pass.", conflict_key="k1"
        )
        t2 = ops._operations_start_coding_task(
            db, "Second task", "Second coding task instructions with enough detail.", "Tests pass.", conflict_key="k2"
        )
        claim = ops._operations_claim_worker_task(db, "oidc-token-1", preferred_task_id=t2["task_id"], preferred_kind="coding")
        assert claim["kind"] == "coding"
        assert claim["task_id"] == t2["task_id"]

        # Verify single active code_deployment enforcement in claim
        dep1 = OperationsAction(
            action_type="code_deployment",
            payload=json.dumps({"task_id": t1["task_id"], "branch": "ops/b1", "commit_sha": COMMIT_SHA}),
            reason="deploy 1",
            status="running",
        )
        dep2 = OperationsAction(
            action_type="code_deployment",
            payload=json.dumps({"task_id": t2["task_id"], "branch": "ops/b2", "commit_sha": COMMIT_SHA_2}),
            reason="deploy 2",
            status="queued",
        )
        db.add_all([dep1, dep2])
        db.commit()

        claim2 = ops._operations_claim_worker_task(db, "oidc-token-2", preferred_task_id=dep2.id, preferred_kind="deployment")
        # dep2 cannot be claimed while dep1 is running; falls back to t1 coding task
        assert claim2["kind"] == "coding"
        assert claim2["task_id"] == t1["task_id"]
    finally:
        db.close()


def test_full_lifecycle_worker_reports_notifications_and_release_gate(monkeypatch):
    _engine, SessionFactory = _make_session_factory()
    dispatched, _gh = _setup_github_and_oidc(monkeypatch, allow_deploy=True)
    _override_db_and_auth(monkeypatch, SessionFactory)
    try:
        with TestClient(main.app) as client:
            create_resp = client.post("/api/settings/coding-tasks", json={
                "title": "Add audit trail endpoint",
                "instructions": "Add full audit trail serialization and verify with pytest.",
                "acceptanceTest": "All coding task tests pass.",
                "conflictKey": "audit-trail",
                "preApprovedForImplementation": True,
            })
            assert create_resp.status_code == 200
            task_id = create_resp.json()["task"]["id"]
            assert create_resp.json()["task"]["lifecycleState"] == "queued"

            # Claim
            claim_resp = client.post(
                f"/api/internal/operations/worker-claim?task_id={task_id}&kind=coding",
                headers={"Authorization": "Bearer oidc-token-1"},
            )
            assert claim_resp.status_code == 200
            assert claim_resp.json()["task_id"] == task_id

            tasks_resp = client.get("/api/settings/coding-tasks").json()["tasks"]
            assert tasks_resp[0]["lifecycleState"] == "claimed"
            assert tasks_resp[0]["workerClaimedAt"] is not None

            # Report running -> review_ready
            for outcome, extra in (
                ("running", {}),
                ("review_ready", {
                    "branch": f"ops/task-{task_id}",
                    "commitSha": COMMIT_SHA,
                    "baseSha": MAIN_SHA,
                    "verification": {"pytest": "passed"},
                }),
            ):
                rep = client.post(
                    "/api/internal/operations/worker-report",
                    headers={"Authorization": "Bearer oidc-token-1"},
                    json={"actionId": task_id, "outcome": outcome, **extra},
                )
                assert rep.status_code == 200

            tasks_resp = client.get("/api/settings/coding-tasks").json()["tasks"]
            assert tasks_resp[0]["lifecycleState"] == "deployment_awaiting_approval"
            assert tasks_resp[0]["verification"] == {"pytest": "passed"}

            # Notifications emitted for task_review_ready and deployment_awaiting_approval
            notifs = client.get("/api/settings/operations-notifications").json()
            assert notifs["unreadCount"] == 2
            event_types = {n["eventType"] for n in notifs["notifications"]}
            assert {"task_review_ready", "deployment_awaiting_approval"} <= event_types

            # Propose release
            prop_resp = client.post(f"/api/settings/coding-tasks/{task_id}/propose-release")
            assert prop_resp.status_code == 200
            dep_id = prop_resp.json()["deploymentActionId"]
            phrase = prop_resp.json()["confirmationPhrase"]
            assert phrase == f"deploy {dep_id}"
            assert prop_resp.json()["task"]["lifecycleState"] == "deployment_awaiting_approval"

            # preApprovedForImplementation NEVER bypasses deploy confirmation
            bad_deploy = client.post(f"/api/settings/coding-tasks/{task_id}/deploy", json={"confirmation": "yes"})
            assert bad_deploy.status_code == 409

            # Exact confirmation queues deployment & dispatches kind="deployment"
            dispatched.clear()
            good_deploy = client.post(f"/api/settings/coding-tasks/{task_id}/deploy", json={"confirmation": phrase})
            assert good_deploy.status_code == 200
            assert good_deploy.json()["task"]["lifecycleState"] == "deploying"
            assert good_deploy.json()["task"]["deploymentApprovedBy"] == "owner"
            assert dispatched == [{"task_id": dep_id, "kind": "deployment"}]

            # Worker reports deployed
            rep_dep = client.post(
                "/api/internal/operations/worker-report",
                headers={"Authorization": "Bearer oidc-token-1"},
                json={"actionId": dep_id, "outcome": "deployed", "healthUrl": "https://app.example/api/health"},
            )
            assert rep_dep.status_code == 200

            final_task = client.get("/api/settings/coding-tasks").json()["tasks"][0]
            assert final_task["lifecycleState"] == "deployed"
            assert final_task["finalDeploymentStatus"] == "pushed"
            assert final_task["healthUrl"] == "https://app.example/api/health"
            assert final_task["reviewApprovedBy"] == "watchdog"
            assert final_task["deploymentApprovedBy"] == "owner"

            # Mark notification read & read-all
            notifs = client.get("/api/settings/operations-notifications").json()
            first_id = notifs["notifications"][0]["id"]
            assert client.post(f"/api/settings/operations-notifications/{first_id}/read").status_code == 200
            assert client.post("/api/settings/operations-notifications/read-all").status_code == 200
            assert client.get("/api/settings/operations-notifications").json()["unreadCount"] == 0
    finally:
        main.app.dependency_overrides.clear()


def test_stale_recovery_and_one_click_requeue(monkeypatch):
    _engine, SessionFactory = _make_session_factory()
    _setup_github_and_oidc(monkeypatch)
    _override_db_and_auth(monkeypatch, SessionFactory)
    try:
        with TestClient(main.app) as client:
            created = client.post("/api/settings/coding-tasks", json={
                "title": "Stale candidate",
                "instructions": "Update booking helper safely with tests.",
                "conflictKey": "booking-helper",
            }).json()["task"]
            task_id = created["id"]
            client.post(
                f"/api/internal/operations/worker-claim?task_id={task_id}&kind=coding",
                headers={"Authorization": "Bearer oidc-token-1"},
            )
            client.post(
                "/api/internal/operations/worker-report",
                headers={"Authorization": "Bearer oidc-token-1"},
                json={"actionId": task_id, "outcome": "stale"},
            )
            req = client.post(f"/api/settings/coding-tasks/{task_id}/requeue")
            assert req.status_code == 200
            assert req.json()["requeuedFromTaskId"] == task_id
            assert req.json()["task"]["id"] != task_id
            assert req.json()["task"]["conflictKey"] == "booking-helper"
            assert req.json()["task"]["lifecycleState"] == "queued"
    finally:
        main.app.dependency_overrides.clear()


def test_business_assistant_respects_pre_approved_false():
    _engine, SessionFactory = _make_session_factory()
    db = SessionFactory()
    try:
        res = business.execute_business_assistant_tool(
            db,
            "create_maintenance_handoff",
            {
                "title": "Improve booking confirmation text",
                "category": "feature_request",
                "observed_behavior": "Confirmation text is terse.",
                "affected_area": "booking_service",
                "user_impact": "Customers ask follow-up questions.",
                "desired_outcome": "Include parking note in confirmation.",
            },
            "Please check if we should do this",
            pre_approved=False,
        )
        assert res["status"] == "ticket_created"
        assert res["ticket_status"] == "awaiting_authorisation"
        assert res["coding_task_id"] is None
        ticket = db.get(SupportTicket, res["ticket_id"])
        assert ticket.desired_outcome == "Include parking note in confirmation."
    finally:
        db.close()


def test_authorised_ticket_list_and_detail_return_safe_complete_submission(monkeypatch):
    _engine, SessionFactory = _make_session_factory()
    _override_db_and_auth(monkeypatch, SessionFactory)
    db = SessionFactory()
    try:
        ticket = SupportTicket(
            source="user_assistant",
            category="bug",
            title="Booking total is stale",
            observed_behavior="The displayed total does not update after an add-on is selected.",
            affected_area="Booking total",
            user_impact="The user cannot confirm the amount due.",
            evidence="Reproduced in the booking form.",
            desired_outcome="The total updates immediately after an add-on changes.",
            status="awaiting_authorisation",
        )
        legacy_ticket = SupportTicket(
            source="business_assistant",
            category="upgrade",
            title="Legacy ticket",
            observed_behavior="Stored before outcomes were retained.",
            affected_area="Settings",
            user_impact="Unknown.",
            evidence="",
            desired_outcome=None,
            status="needs_review",
        )
        db.add_all([ticket, legacy_ticket])
        db.commit()
        ticket_id = ticket.id
        legacy_ticket_id = legacy_ticket.id
    finally:
        db.close()

    try:
        with TestClient(main.app) as client:
            listing = client.get("/api/settings/support-tickets")
            assert listing.status_code == 200
            list_items = listing.json()["tickets"]
            assert {item["id"] for item in list_items} == {ticket_id, legacy_ticket_id}
            assert all("observedBehavior" not in item for item in list_items)

            detail = client.get(f"/api/settings/support-tickets/{ticket_id}")
            assert detail.status_code == 200
            payload = detail.json()["ticket"]
            assert payload["observedBehavior"] == "The displayed total does not update after an add-on is selected."
            assert payload["userImpact"] == "The user cannot confirm the amount due."
            assert payload["evidence"] == "Reproduced in the booking form."
            assert payload["desiredOutcome"] == "The total updates immediately after an add-on changes."
            assert payload["status"] == "awaiting_authorisation"
            assert payload["createdAt"]
            assert payload["updatedAt"]
            assert set(payload) == {
                "id",
                "source",
                "category",
                "title",
                "observedBehavior",
                "affectedArea",
                "userImpact",
                "evidence",
                "desiredOutcome",
                "status",
                "resolutionSummary",
                "codingTaskId",
                "deploymentActionId",
                "deploymentState",
                "createdAt",
                "updatedAt",
            }
            # Private coding instructions and worker output are never part of the ticket response.
            assert "instructions" not in payload
            assert "workerOutput" not in payload

            legacy_detail = client.get(f"/api/settings/support-tickets/{legacy_ticket_id}")
            assert legacy_detail.status_code == 200
            assert legacy_detail.json()["ticket"]["desiredOutcome"] is None
    finally:
        main.app.dependency_overrides.clear()


def test_support_ticket_desired_outcome_additive_migration():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE support_tickets (id VARCHAR PRIMARY KEY)")

    ensure_additive_schema(engine)

    with engine.connect() as connection:
        columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(support_tickets)")}
    assert "desired_outcome" in columns


def test_turbo_mode_auto_proposes_and_auto_deploys_on_review_ready(monkeypatch):
    _engine, SessionFactory = _make_session_factory()
    dispatched, _gh = _setup_github_and_oidc(monkeypatch, allow_deploy=True)
    _override_db_and_auth(monkeypatch, SessionFactory)
    try:
        with TestClient(main.app) as client:
            create_resp = client.post("/api/settings/coding-tasks", json={
                "title": "Turbo feature delivery",
                "instructions": "Implement turbo feature and run full verification.",
                "acceptanceTest": "All tests pass.",
                "conflictKey": "turbo-1",
                "turboMode": True,
            })
            assert create_resp.status_code == 200
            task = create_resp.json()["task"]
            assert task["turboMode"] is True
            task_id = task["id"]

            claim_resp = client.post(
                f"/api/internal/operations/worker-claim?task_id={task_id}&kind=coding",
                headers={"Authorization": "Bearer oidc-token-1"},
            )
            assert claim_resp.status_code == 200

            dispatched.clear()
            rep = client.post(
                "/api/internal/operations/worker-report",
                headers={"Authorization": "Bearer oidc-token-1"},
                json={
                    "actionId": task_id,
                    "outcome": "review_ready",
                    "branch": f"ops/task-{task_id}",
                    "commitSha": COMMIT_SHA,
                    "baseSha": MAIN_SHA,
                    "verification": {"pytest": "passed"},
                },
            )
            assert rep.status_code == 200

            updated = client.get("/api/settings/coding-tasks").json()["tasks"][0]
            assert updated["lifecycleState"] == "deploying"
            assert updated["deploymentApprovedBy"] == "turbo_watchdog"
            dep_id = updated["deploymentActionId"]
            assert dep_id
            assert dispatched == [{"task_id": dep_id, "kind": "deployment"}]

            db = SessionFactory()
            try:
                msgs = db.query(main.OperationsChatMessage).order_by(main.OperationsChatMessage.id.asc()).all()
                assert any(
                    m.role == "assistant" and "Turbo Mode: automated checks passed — deploying to production now." in m.content
                    for m in msgs
                )
            finally:
                db.close()

            rep_dep = client.post(
                "/api/internal/operations/worker-report",
                headers={"Authorization": "Bearer oidc-token-1"},
                json={"actionId": dep_id, "outcome": "deployed", "healthUrl": "https://app.example/api/health"},
            )
            assert rep_dep.status_code == 200

            db = SessionFactory()
            try:
                msgs = db.query(main.OperationsChatMessage).order_by(main.OperationsChatMessage.id.asc()).all()
                assert any(
                    m.role == "assistant" and "https://app.example/api/health" in m.content
                    for m in msgs
                )
            finally:
                db.close()
    finally:
        main.app.dependency_overrides.clear()


def test_turbo_mode_handles_deployment_busy_and_retries_on_watchdog_tick(monkeypatch):
    _engine, SessionFactory = _make_session_factory()
    dispatched, _gh = _setup_github_and_oidc(monkeypatch, allow_deploy=True)
    _override_db_and_auth(monkeypatch, SessionFactory)
    monkeypatch.setattr(ops, "SessionLocal", SessionFactory)
    try:
        db = SessionFactory()
        try:
            blocking_dep = OperationsAction(
                action_type="code_deployment",
                payload=json.dumps({"task_id": "other-task", "branch": "ops/other", "commit_sha": COMMIT_SHA_2}),
                reason="active deployment",
                status="running",
            )
            db.add(blocking_dep)
            db.commit()
            blocking_dep_id = blocking_dep.id
        finally:
            db.close()

        with TestClient(main.app) as client:
            created = client.post("/api/settings/coding-tasks", json={
                "title": "Turbo busy retry task",
                "instructions": "Add endpoint while another deployment is running.",
                "conflictKey": "turbo-busy",
                "turboMode": True,
            }).json()["task"]
            task_id = created["id"]

            client.post(
                f"/api/internal/operations/worker-claim?task_id={task_id}&kind=coding",
                headers={"Authorization": "Bearer oidc-token-1"},
            )
            dispatched.clear()
            rep = client.post(
                "/api/internal/operations/worker-report",
                headers={"Authorization": "Bearer oidc-token-1"},
                json={
                    "actionId": task_id,
                    "outcome": "review_ready",
                    "branch": f"ops/task-{task_id}",
                    "commitSha": COMMIT_SHA,
                    "baseSha": MAIN_SHA,
                    "verification": {"pytest": "passed"},
                },
            )
            assert rep.status_code == 200

            task_now = client.get("/api/settings/coding-tasks").json()["tasks"][0]
            assert task_now["lifecycleState"] == "review_ready"
            assert dispatched == []

            db = SessionFactory()
            try:
                raw_task = db.get(OperationsAction, task_id)
                assert "review_ready" not in (ops._operations_action_payload(raw_task).get("watchdog_notified_states") or [])
                blocker = db.get(OperationsAction, blocking_dep_id)
                blocker.status = "pushed"
                db.commit()
            finally:
                db.close()

            ops.run_coding_task_watchdog_tick()

            task_after = client.get("/api/settings/coding-tasks").json()["tasks"][0]
            assert task_after["lifecycleState"] == "deploying"
            assert task_after["deploymentApprovedBy"] == "turbo_watchdog"
            assert len(dispatched) == 1 and dispatched[0]["kind"] == "deployment"
    finally:
        main.app.dependency_overrides.clear()


def test_non_turbo_auto_prepares_release_and_posts_chat_summary_with_deploy_gate(monkeypatch):
    _engine, SessionFactory = _make_session_factory()
    _setup_github_and_oidc(monkeypatch, allow_deploy=True)
    _override_db_and_auth(monkeypatch, SessionFactory)
    try:
        with TestClient(main.app) as client:
            created = client.post("/api/settings/coding-tasks", json={
                "title": "Standard review task",
                "instructions": "Update validation and keep manual deploy gate.",
                "conflictKey": "non-turbo",
            }).json()["task"]
            assert created["turboMode"] is False
            task_id = created["id"]

            client.post(
                f"/api/internal/operations/worker-claim?task_id={task_id}&kind=coding",
                headers={"Authorization": "Bearer oidc-token-1"},
            )
            rep = client.post(
                "/api/internal/operations/worker-report",
                headers={"Authorization": "Bearer oidc-token-1"},
                json={
                    "actionId": task_id,
                    "outcome": "review_ready",
                    "branch": f"ops/task-{task_id}",
                    "commitSha": COMMIT_SHA,
                    "baseSha": MAIN_SHA,
                    "verification": {"pytest": "passed"},
                },
            )
            assert rep.status_code == 200

            task_now = client.get("/api/settings/coding-tasks").json()["tasks"][0]
            assert task_now["lifecycleState"] == "deployment_awaiting_approval"
            phrase = task_now["deploymentConfirmationPhrase"]
            assert phrase and phrase.startswith("deploy ")

            bad_deploy = client.post(f"/api/settings/coding-tasks/{task_id}/deploy", json={"confirmation": "wrong"})
            assert bad_deploy.status_code == 409

            db = SessionFactory()
            try:
                msgs = db.query(main.OperationsChatMessage).all()
                assert any(m.role == "assistant" and phrase in m.content for m in msgs)
            finally:
                db.close()
    finally:
        main.app.dependency_overrides.clear()


def test_requeue_coding_task_preserves_turbo_mode(monkeypatch):
    _engine, SessionFactory = _make_session_factory()
    _setup_github_and_oidc(monkeypatch)
    _override_db_and_auth(monkeypatch, SessionFactory)
    try:
        with TestClient(main.app) as client:
            created = client.post("/api/settings/coding-tasks", json={
                "title": "Turbo stale candidate",
                "instructions": "Update booking helper safely with turbo mode.",
                "conflictKey": "turbo-stale",
                "turboMode": True,
            }).json()["task"]
            assert created["turboMode"] is True
            task_id = created["id"]

            client.post(
                f"/api/internal/operations/worker-claim?task_id={task_id}&kind=coding",
                headers={"Authorization": "Bearer oidc-token-1"},
            )
            client.post(
                "/api/internal/operations/worker-report",
                headers={"Authorization": "Bearer oidc-token-1"},
                json={"actionId": task_id, "outcome": "stale"},
            )
            req = client.post(f"/api/settings/coding-tasks/{task_id}/requeue")
            assert req.status_code == 200
            assert req.json()["task"]["turboMode"] is True
    finally:
        main.app.dependency_overrides.clear()


def test_start_coding_task_schema_and_tool_forwarding(monkeypatch):
    schema = next(item for item in ops.OPERATIONS_TOOL_SCHEMAS if item.get("name") == "start_coding_task")
    params = schema["parameters"]
    assert params["properties"]["conflict_key"] == {"type": "string"}
    assert params["properties"]["turbo_mode"] == {"type": "boolean"}
    assert params["required"] == ["title", "instructions", "acceptance_test"]
    assert params["additionalProperties"] is False

    captured = []

    def fake_start(db, title, instructions, acceptance_test, **kwargs):
        captured.append({
            "title": title,
            "instructions": instructions,
            "acceptance_test": acceptance_test,
            "kwargs": kwargs,
        })
        return {"status": "queued", "task_id": "task-1"}

    monkeypatch.setattr(ops, "_operations_start_coding_task", fake_start)
    monkeypatch.setattr(main, "_operations_start_coding_task", fake_start)
    _engine, SessionFactory = _make_session_factory()
    db = SessionFactory()
    try:
        res1 = ops.execute_operations_tool(
            db,
            "start_coding_task",
            {
                "title": "Fix calendar sync",
                "instructions": "Update the calendar sync helper and add unit test coverage.",
                "acceptance_test": "pytest backend/test_operations_upgrade.py passes",
                "conflict_key": "calendar-sync",
                "turbo_mode": True,
            },
            "Implement calendar sync fix",
        )
        assert res1["status"] == "queued"
        assert captured[-1]["kwargs"] == {"conflict_key": "calendar-sync", "turbo_mode": True}

        # Verify callers without conflict_key / turbo_mode still work without kwargs
        monkeypatch.setattr(ops, "_operations_start_coding_task", lambda *_args: {"status": "queued", "task_id": "task-2"})
        monkeypatch.setattr(main, "_operations_start_coding_task", lambda *_args: {"status": "queued", "task_id": "task-2"})
        res2 = ops.execute_operations_tool(
            db,
            "start_coding_task",
            {
                "title": "Fix calendar sync",
                "instructions": "Update the calendar sync helper and add unit test coverage.",
                "acceptance_test": "pytest backend/test_operations_upgrade.py passes",
            },
            "Implement calendar sync fix",
        )
        assert res2["status"] == "queued"
    finally:
        db.close()


def test_operations_console_rate_limit_error_surfaces_specific_message(monkeypatch):
    import asyncio

    class RateLimitError(Exception):
        pass

    captured = {}

    async def _never_stop(_run_id):
        return False

    def _raise_rate_limit(_messages, _timeout):
        raise RateLimitError("Too many requests")

    def _capture_finish(run_id, status, message, **kwargs):
        captured["run_id"] = run_id
        captured["status"] = status
        captured["message"] = message
        captured.update(kwargs)

    for target in (ops, main):
        if hasattr(target, "_load_agent_console_context"):
            monkeypatch.setattr(target, "_load_agent_console_context", lambda _run_id: ([], []))
        if hasattr(target, "_agent_record_running"):
            monkeypatch.setattr(target, "_agent_record_running", lambda _run_id: None)
        if hasattr(target, "_agent_stop_before_next_operation"):
            monkeypatch.setattr(target, "_agent_stop_before_next_operation", _never_stop)
        if hasattr(target, "_agent_model_step"):
            monkeypatch.setattr(target, "_agent_model_step", _raise_rate_limit)
        if hasattr(target, "_finish_agent_run"):
            monkeypatch.setattr(target, "_finish_agent_run", _capture_finish)

    asyncio.run(ops._run_agent_console("run-rate-limit", "Check status", 2))

    assert captured["run_id"] == "run-rate-limit"
    assert captured["status"] == "failed"
    assert captured["event_type"] == "error"
    assert captured["error"] == "RateLimitError"
    assert "RateLimitError" in captured["message"]
    assert "rate limit" in captured["message"].lower()
    assert "quota" in captured["message"].lower()


def test_agent_model_step_uses_8000_max_completion_tokens(monkeypatch):
    parse_calls = []
    expected_step = ops.AgentStep(
        thought="Task is complete.",
        status_note="Done",
        action="complete",
        arguments_json=json.dumps({"summary": "Completed"}),
    )

    class FakeCompletions:
        def parse(self, **kwargs):
            parse_calls.append(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(parsed=expected_step))]
            )

    class FakeClient:
        def __init__(self):
            self.beta = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))

        def with_options(self, **_kwargs):
            return self

    monkeypatch.setattr(ops, "_ai_client", lambda: FakeClient())
    messages = [{"role": "user", "content": "Inspect status"}]
    result = ops._agent_model_step(messages, timeout_seconds=15)

    assert result is expected_step
    assert len(parse_calls) == 1
    assert parse_calls[0]["max_completion_tokens"] == 8000
    assert parse_calls[0]["messages"] == messages
    assert parse_calls[0]["response_format"] is ops.AgentStep


def test_worker_report_allows_expected_commit_after_promotion_and_rejects_unrelated_sha(monkeypatch):
    _engine, SessionFactory = _make_session_factory()
    _dispatched, gh = _setup_github_and_oidc(monkeypatch)
    _override_db_and_auth(monkeypatch, SessionFactory)

    current_main = {"sha": COMMIT_SHA}
    monkeypatch.setattr(gh, "get_ref", lambda _ref: {"object": {"sha": current_main["sha"]}})

    db = SessionFactory()
    try:
        action = OperationsAction(
            id="deploy-action-post-promo",
            action_type="code_deployment",
            status="running",
            reason="Deploy promoted commit",
            payload=json.dumps({
                "title": "Deploy fix",
                "task_id": "task-1",
                "worker_run_id": "9001",
                "commit_sha": COMMIT_SHA,
            }),
        )
        db.add(action)
        db.commit()
    finally:
        db.close()

    try:
        with TestClient(main.app) as client:
            ok_resp = client.post(
                "/api/internal/operations/worker-report",
                headers={"Authorization": "Bearer oidc-token-1"},
                json={"actionId": "deploy-action-post-promo", "outcome": "deployed"},
            )
            assert ok_resp.status_code == 200, ok_resp.text

            current_main["sha"] = COMMIT_SHA_2
            bad_resp = client.post(
                "/api/internal/operations/worker-report",
                headers={"Authorization": "Bearer oidc-token-1"},
                json={"actionId": "deploy-action-post-promo", "outcome": "deployed"},
            )
            assert bad_resp.status_code == 401
    finally:
        main.app.dependency_overrides.clear()
