"""Neutral database infrastructure leaf module.

Contains the SQLAlchemy declarative base, database engine configuration,
session factory, connection pooling, SQLite pragmas, and session dependencies.
This module MUST NOT import anything from `backend.main` or any router module.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Generator
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.orm import declarative_base, sessionmaker, Session

try:
    from backend.core.config import DATABASE_URL
except ImportError:
    from core.config import DATABASE_URL

from sqlalchemy.pool import StaticPool

# SQLite connect arguments
sqlite_connect_args = (
    {"check_same_thread": False, "timeout": 30}
    if DATABASE_URL.startswith("sqlite")
    else {}
)

# Engine singleton
if DATABASE_URL in ("sqlite:///:memory:", "sqlite://"):
    engine = create_engine(
        DATABASE_URL,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
else:
    engine = create_engine(DATABASE_URL, connect_args=sqlite_connect_args)

# Session factory singleton
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

class ModelBase:
    """Declarative base class with automatic extend_existing for multi-context test safety."""
    __table_args__ = {"extend_existing": True}

    @classmethod
    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if hasattr(cls, "__tablename__"):
            ta = getattr(cls, "__table_args__", None)
            if ta is None:
                cls.__table_args__ = {"extend_existing": True}
            elif isinstance(ta, dict):
                ta.setdefault("extend_existing", True)
            elif isinstance(ta, tuple):
                if ta and isinstance(ta[-1], dict):
                    ta[-1].setdefault("extend_existing", True)
                else:
                    cls.__table_args__ = ta + ({"extend_existing": True},)


# Declarative Base
Base = declarative_base(cls=ModelBase)


# SQLite connection pragmas listener
@event.listens_for(engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    """Enable WAL mode, foreign keys, and sensible busy timeouts on SQLite connections."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
    except Exception:
        # Pass silently if underlying connection driver does not support SQLite pragmas
        pass
    finally:
        cursor.close()


def _dyn_engine():
    import sys
    for mod_name in ("backend.main", "main"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, "engine"):
            eng = getattr(mod, "engine")
            if eng is not None:
                return eng
    return engine


def _dyn_session_local():
    import sys
    for mod_name in ("backend.main", "main"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, "SessionLocal"):
            factory = getattr(mod, "SessionLocal")
            if factory is not None:
                return factory
    return SessionLocal


def ensure_additive_schema(target_engine=None) -> None:
    """Idempotently create missing tables and additive SQLite columns without seeding sample rows."""
    try:
        import backend.models.domain  # noqa: F401
    except ImportError:
        try:
            import models.domain  # noqa: F401
        except ImportError:
            pass
    eff_engine = target_engine or _dyn_engine()
    try:
        inspector = inspect(eff_engine)
        has_legacy_events = inspector.has_table("employee_app_events")
        has_user_events = inspector.has_table("user_app_events")
        if has_legacy_events:
            should_rename = not has_user_events
            if has_user_events:
                with eff_engine.connect() as conn:
                    user_count = conn.exec_driver_sql("SELECT COUNT(*) FROM user_app_events").scalar() or 0
                    legacy_count = conn.exec_driver_sql("SELECT COUNT(*) FROM employee_app_events").scalar() or 0
                if user_count == 0 and legacy_count > 0:
                    with eff_engine.begin() as conn:
                        conn.exec_driver_sql("DROP TABLE user_app_events")
                    should_rename = True
            if should_rename:
                with eff_engine.begin() as conn:
                    conn.exec_driver_sql("ALTER TABLE employee_app_events RENAME TO user_app_events")
                    conn.exec_driver_sql("DROP INDEX IF EXISTS ix_employee_app_events_created_at")
                    conn.exec_driver_sql(
                        "CREATE INDEX IF NOT EXISTS ix_user_app_events_created_at "
                        "ON user_app_events (created_at)"
                    )
    except Exception:
        pass
    Base.metadata.create_all(bind=eff_engine)
    try:
        with eff_engine.connect() as conn:
            arr_cols = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(arrival_sessions)").fetchall()}
            if arr_cols:
                for col_name, col_type in (
                    ("thread_id", "VARCHAR"),
                    ("sms_account_key", "VARCHAR"),
                    ("link_nonce", "VARCHAR"),
                    ("arrival_event_id", "VARCHAR"),
                    ("room_details_sent_at", "DATETIME"),
                    ("acknowledged_at", "DATETIME"),
                    ("last_alert_at", "DATETIME"),
                    ("next_alert_at", "DATETIME"),
                    ("deferred_loud_alert_at", "DATETIME"),
                    ("deferred_wait_msg_due_at", "DATETIME"),
                    ("deferred_ai_reply_due_at", "DATETIME"),
                    ("provider_manual_reply_at", "DATETIME"),
                    ("followup_alert_at", "DATETIME"),
                    ("followup_reason", "VARCHAR(64)"),
                    ("followup_alert_active", "BOOLEAN NOT NULL DEFAULT 0"),
                    ("alert_count", "INTEGER NOT NULL DEFAULT 0"),
                    ("booking_end_alarm_at", "DATETIME"),
                    ("booking_end_alarm_active", "BOOLEAN NOT NULL DEFAULT 0"),
                    ("booking_end_alarm_acked_at", "DATETIME"),
                    ("booking_end_alarm_count", "INTEGER NOT NULL DEFAULT 0"),
                    ("voice_guard_until", "DATETIME"),
                    ("client_last_seen_at", "DATETIME"),
                ):
                    if col_name not in arr_cols:
                        conn.exec_driver_sql(f'ALTER TABLE arrival_sessions ADD COLUMN "{col_name}" {col_type}')
                conn.exec_driver_sql(
                    "CREATE INDEX IF NOT EXISTS ix_arrival_sessions_booking_end_alarm_at "
                    "ON arrival_sessions (booking_end_alarm_at)"
                )
                conn.exec_driver_sql(
                    "CREATE INDEX IF NOT EXISTS ix_arrival_sessions_voice_guard_until "
                    "ON arrival_sessions (voice_guard_until)"
                )
                conn.exec_driver_sql(
                    "CREATE INDEX IF NOT EXISTS ix_arrival_sessions_deferred_loud_alert_at "
                    "ON arrival_sessions (deferred_loud_alert_at)"
                )
                conn.exec_driver_sql(
                    "CREATE INDEX IF NOT EXISTS ix_arrival_sessions_deferred_wait_msg_due_at "
                    "ON arrival_sessions (deferred_wait_msg_due_at)"
                )
                conn.exec_driver_sql(
                    "CREATE INDEX IF NOT EXISTS ix_arrival_sessions_deferred_ai_reply_due_at "
                    "ON arrival_sessions (deferred_ai_reply_due_at)"
                )
                conn.commit()
            cal_cols = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(calendar_events)").fetchall()}
            if cal_cols:
                for col_name, col_type in (
                    ("reschedule_count", "INTEGER NOT NULL DEFAULT 0"),
                    ("buffer_minutes", "INTEGER NOT NULL DEFAULT 0"),
                    ("show_duration", "BOOLEAN"),
                ):
                    if col_name not in cal_cols:
                        conn.exec_driver_sql(f'ALTER TABLE calendar_events ADD COLUMN "{col_name}" {col_type}')
                conn.commit()
            chat_cols = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(arrival_chat_messages)").fetchall()}
            if chat_cols and "image_url" not in chat_cols:
                conn.exec_driver_sql('ALTER TABLE arrival_chat_messages ADD COLUMN "image_url" VARCHAR')
                conn.commit()
            msg_cols = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(messages)").fetchall()}
            if msg_cols:
                for col_name, col_type in (
                    ("delivery_status", "VARCHAR"),
                    ("gateway_message_id", "VARCHAR"),
                    ("image_url", "VARCHAR"),
                ):
                    if col_name not in msg_cols:
                        conn.exec_driver_sql(f'ALTER TABLE messages ADD COLUMN "{col_name}" {col_type}')
                conn.commit()
            bulk_rec_cols = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(bulk_sms_recipients)").fetchall()}
            if bulk_rec_cols and "position" not in bulk_rec_cols:
                conn.exec_driver_sql('ALTER TABLE bulk_sms_recipients ADD COLUMN "position" INTEGER NOT NULL DEFAULT 0')
                conn.commit()
            test_notif_cols = {
                r[1] for r in conn.exec_driver_sql("PRAGMA table_info(user_notification_test_runs)").fetchall()
            }
            if test_notif_cols:
                for col_name, col_type in (
                    ("ack_mode", "VARCHAR"),
                    ("sequence_id", "VARCHAR"),
                    ("step_index", "INTEGER"),
                    ("step_total", "INTEGER"),
                ):
                    if col_name not in test_notif_cols:
                        conn.exec_driver_sql(
                            f'ALTER TABLE user_notification_test_runs ADD COLUMN "{col_name}" {col_type}'
                        )
                conn.exec_driver_sql(
                    "CREATE INDEX IF NOT EXISTS ix_user_notification_test_runs_sequence_id "
                    "ON user_notification_test_runs (sequence_id)"
                )
                conn.commit()
            ticket_cols = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(support_tickets)").fetchall()}
            if ticket_cols and "desired_outcome" not in ticket_cols:
                # Legacy rows intentionally retain NULL: no outcome should be invented for them.
                conn.exec_driver_sql('ALTER TABLE support_tickets ADD COLUMN "desired_outcome" TEXT')
                conn.commit()
    except Exception:
        pass


def init_db():
    """Create database tables, run additive SQLite column migrations, and seed initial records if empty."""
    import uuid
    from datetime import datetime, timedelta

    eff_engine = _dyn_engine()
    ensure_additive_schema(eff_engine)

    # Auto-migration for SQLite columns on calendar_events
    try:
        with eff_engine.connect() as conn:
            try:
                result = conn.exec_driver_sql("PRAGMA table_info(calendar_events)").fetchall()
                col_names = [row[1] for row in result]
                if "status" not in col_names:
                    conn.exec_driver_sql("ALTER TABLE calendar_events ADD COLUMN status VARCHAR DEFAULT 'scheduled'")
                if "notes" not in col_names:
                    conn.exec_driver_sql("ALTER TABLE calendar_events ADD COLUMN notes TEXT")
                if "sms_account_key" not in col_names:
                    conn.exec_driver_sql("ALTER TABLE calendar_events ADD COLUMN sms_account_key VARCHAR")
                if "thread_id" not in col_names:
                    conn.exec_driver_sql("ALTER TABLE calendar_events ADD COLUMN thread_id VARCHAR")
                for col_name, col_type in (
                    ("reschedule_count", "INTEGER NOT NULL DEFAULT 0"),
                    ("buffer_minutes", "INTEGER NOT NULL DEFAULT 0"),
                    ("show_duration", "BOOLEAN"),
                ):
                    if col_name not in col_names:
                        conn.exec_driver_sql(f'ALTER TABLE calendar_events ADD COLUMN "{col_name}" {col_type}')
                conn.exec_driver_sql(
                    "CREATE INDEX IF NOT EXISTS ix_calendar_events_sms_account_key "
                    "ON calendar_events (sms_account_key)"
                )
                conn.exec_driver_sql(
                    "CREATE INDEX IF NOT EXISTS ix_calendar_events_thread_id ON calendar_events (thread_id)"
                )
                conn.commit()
            except Exception:
                pass

            try:
                thread_columns = {
                    row[1] for row in conn.exec_driver_sql("PRAGMA table_info(threads)").fetchall()
                }
                if thread_columns:
                    unique_indexes = []
                    for index_row in conn.exec_driver_sql("PRAGMA index_list(threads)").fetchall():
                        if index_row[2]:
                            columns = [
                                row[2]
                                for row in conn.exec_driver_sql(
                                    f'PRAGMA index_info("{index_row[1]}")'
                                ).fetchall()
                            ]
                            unique_indexes.append(columns)
                    needs_sms_rebuild = (
                        "sms_account_key" not in thread_columns
                        or ["customer_phone"] in unique_indexes
                    )
                    if needs_sms_rebuild:
                        conn.commit()
                        raw = eff_engine.raw_connection()
                        cursor = raw.cursor()
                        try:
                            cursor.execute("PRAGMA foreign_keys=OFF")
                            cursor.execute("BEGIN IMMEDIATE")
                            cursor.execute("""
                                CREATE TABLE threads_dual_sms (
                                    id VARCHAR NOT NULL PRIMARY KEY,
                                    customer_phone VARCHAR NOT NULL,
                                    sms_account_key VARCHAR NOT NULL DEFAULT 'primary',
                                    state VARCHAR NOT NULL DEFAULT 'auto-reply',
                                    priority VARCHAR NOT NULL DEFAULT 'medium',
                                    assigned_agent_id VARCHAR,
                                    sla_due_at DATETIME NOT NULL,
                                    unread_count INTEGER NOT NULL DEFAULT 0,
                                    auto_reply_enabled BOOLEAN NOT NULL DEFAULT 1,
                                    pending_slots TEXT,
                                    pending_booking TEXT,
                                    created_at DATETIME NOT NULL,
                                    updated_at DATETIME NOT NULL,
                                    CONSTRAINT uq_threads_sms_account_phone
                                        UNIQUE (sms_account_key, customer_phone)
                                )
                            """)
                            pending_booking_expr = "pending_booking" if "pending_booking" in thread_columns else "NULL"
                            sms_account_expr = "COALESCE(sms_account_key, 'primary')" if "sms_account_key" in thread_columns else "'primary'"
                            cursor.execute(f"""
                                INSERT INTO threads_dual_sms (
                                    id, customer_phone, sms_account_key, state, priority,
                                    assigned_agent_id, sla_due_at, unread_count,
                                    auto_reply_enabled, pending_slots, pending_booking,
                                    created_at, updated_at
                                )
                                SELECT id, customer_phone, {sms_account_expr}, state, priority,
                                       assigned_agent_id, sla_due_at, unread_count,
                                       auto_reply_enabled, pending_slots, {pending_booking_expr},
                                       created_at, updated_at
                                FROM threads
                            """)
                            cursor.execute("DROP TABLE threads")
                            cursor.execute("ALTER TABLE threads_dual_sms RENAME TO threads")
                            cursor.execute("CREATE INDEX ix_threads_customer_phone ON threads (customer_phone)")
                            cursor.execute("CREATE INDEX ix_threads_sms_account_key ON threads (sms_account_key)")
                            raw.commit()
                        except Exception:
                            raw.rollback()
                            raise
                        finally:
                            cursor.execute("PRAGMA foreign_keys=ON")
                            cursor.close()
                            raw.close()
                    elif "pending_booking" not in thread_columns:
                        conn.exec_driver_sql("ALTER TABLE threads ADD COLUMN pending_booking TEXT")
                    conn.commit()
            except Exception:
                pass

            try:
                arrival_columns = {
                    row[1] for row in conn.exec_driver_sql("PRAGMA table_info(arrival_sessions)").fetchall()
                }
                if arrival_columns:
                    additive_columns = {
                        "thread_id": "VARCHAR",
                        "sms_account_key": "VARCHAR",
                        "link_nonce": "VARCHAR",
                        "arrival_event_id": "VARCHAR",
                        "room_details_sent_at": "DATETIME",
                        "acknowledged_at": "DATETIME",
                        "last_alert_at": "DATETIME",
                        "next_alert_at": "DATETIME",
                        "deferred_loud_alert_at": "DATETIME",
                        "deferred_wait_msg_due_at": "DATETIME",
                        "deferred_ai_reply_due_at": "DATETIME",
                        "provider_manual_reply_at": "DATETIME",
                        "followup_alert_at": "DATETIME",
                        "followup_reason": "VARCHAR(64)",
                        "followup_alert_active": "BOOLEAN NOT NULL DEFAULT 0",
                        "alert_count": "INTEGER NOT NULL DEFAULT 0",
                        "booking_end_alarm_at": "DATETIME",
                        "booking_end_alarm_active": "BOOLEAN NOT NULL DEFAULT 0",
                        "booking_end_alarm_acked_at": "DATETIME",
                        "booking_end_alarm_count": "INTEGER NOT NULL DEFAULT 0",
                        "voice_guard_until": "DATETIME",
                        "client_last_seen_at": "DATETIME",
                    }
                    for column_name, column_type in additive_columns.items():
                        if column_name not in arrival_columns:
                            conn.exec_driver_sql(
                                f'ALTER TABLE arrival_sessions ADD COLUMN "{column_name}" {column_type}'
                            )
                    conn.exec_driver_sql(
                        "CREATE INDEX IF NOT EXISTS ix_arrival_sessions_thread_id ON arrival_sessions (thread_id)"
                    )
                    conn.exec_driver_sql(
                        "CREATE INDEX IF NOT EXISTS ix_arrival_sessions_sms_account_key ON arrival_sessions (sms_account_key)"
                    )
                    conn.exec_driver_sql(
                        "CREATE UNIQUE INDEX IF NOT EXISTS ix_arrival_sessions_arrival_event_id "
                        "ON arrival_sessions (arrival_event_id)"
                    )
                    conn.exec_driver_sql(
                        "CREATE INDEX IF NOT EXISTS ix_arrival_sessions_acknowledged_at "
                        "ON arrival_sessions (acknowledged_at)"
                    )
                    conn.exec_driver_sql(
                        "CREATE INDEX IF NOT EXISTS ix_arrival_sessions_next_alert_at "
                        "ON arrival_sessions (next_alert_at)"
                    )
                    conn.exec_driver_sql(
                        "CREATE INDEX IF NOT EXISTS ix_arrival_sessions_followup_alert_at "
                        "ON arrival_sessions (followup_alert_at)"
                    )
                    conn.exec_driver_sql(
                        "CREATE INDEX IF NOT EXISTS ix_arrival_sessions_booking_end_alarm_at "
                        "ON arrival_sessions (booking_end_alarm_at)"
                    )
                    conn.exec_driver_sql(
                        "CREATE INDEX IF NOT EXISTS ix_arrival_sessions_voice_guard_until "
                        "ON arrival_sessions (voice_guard_until)"
                    )
                    conn.exec_driver_sql(
                        "CREATE INDEX IF NOT EXISTS ix_arrival_sessions_deferred_loud_alert_at "
                        "ON arrival_sessions (deferred_loud_alert_at)"
                    )
                    conn.exec_driver_sql(
                        "CREATE INDEX IF NOT EXISTS ix_arrival_sessions_deferred_wait_msg_due_at "
                        "ON arrival_sessions (deferred_wait_msg_due_at)"
                    )
                    conn.exec_driver_sql(
                        "CREATE INDEX IF NOT EXISTS ix_arrival_sessions_deferred_ai_reply_due_at "
                        "ON arrival_sessions (deferred_ai_reply_due_at)"
                    )
                    conn.commit()
                conn.exec_driver_sql("""
                    CREATE TABLE IF NOT EXISTS arrival_call_sessions (
                        id VARCHAR NOT NULL PRIMARY KEY,
                        arrival_session_id VARCHAR NOT NULL REFERENCES arrival_sessions(id) ON DELETE CASCADE,
                        caller VARCHAR NOT NULL,
                        status VARCHAR NOT NULL DEFAULT 'ringing',
                        offer_sdp TEXT NOT NULL,
                        answer_sdp TEXT,
                        client_candidates_json TEXT NOT NULL DEFAULT '[]',
                        provider_candidates_json TEXT NOT NULL DEFAULT '[]',
                        sms_wake_sent BOOLEAN NOT NULL DEFAULT 0,
                        created_at DATETIME NOT NULL,
                        answered_at DATETIME,
                        ended_at DATETIME,
                        updated_at DATETIME NOT NULL
                    )
                """)
                conn.exec_driver_sql(
                    "CREATE INDEX IF NOT EXISTS ix_arrival_call_sessions_arrival_session_id "
                    "ON arrival_call_sessions (arrival_session_id)"
                )
                conn.commit()
            except Exception:
                pass

            try:
                outbound_columns = {
                    row[1] for row in conn.exec_driver_sql("PRAGMA table_info(outbound_queue)").fetchall()
                }
                if outbound_columns and "delivered_at" not in outbound_columns:
                    conn.exec_driver_sql("ALTER TABLE outbound_queue ADD COLUMN delivered_at DATETIME")
                    conn.commit()
                if outbound_columns and "image_url" not in outbound_columns:
                    conn.exec_driver_sql("ALTER TABLE outbound_queue ADD COLUMN image_url VARCHAR")
                    conn.commit()
                if outbound_columns and "client_id" not in outbound_columns:
                    conn.exec_driver_sql("ALTER TABLE outbound_queue ADD COLUMN client_id VARCHAR")
                    conn.commit()
                if outbound_columns and "retry_count" not in outbound_columns:
                    conn.exec_driver_sql("ALTER TABLE outbound_queue ADD COLUMN retry_count INTEGER DEFAULT 0")
                    conn.commit()
                if outbound_columns and "calendar_data" not in outbound_columns:
                    conn.exec_driver_sql("ALTER TABLE outbound_queue ADD COLUMN calendar_data TEXT")
                    conn.commit()
                if outbound_columns:
                    conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_outbound_queue_client_id ON outbound_queue (client_id)")
                    conn.commit()
            except Exception as e:
                import logging
                logging.getLogger(__name__).warning("outbound_queue migration error: %s", e)
    except Exception:
        pass

    # Seed sample initial bookings & threads if empty
    factory = _dyn_session_local()
    db = factory()
    try:
        try:
            from backend.models.domain import CalendarEvent, Thread, Message
        except ImportError:
            from models.domain import CalendarEvent, Thread, Message

        if CalendarEvent is not None and db.query(CalendarEvent).count() == 0:
            now_dt = datetime.utcnow()
            today_9am = now_dt.replace(hour=9, minute=0, second=0, microsecond=0)
            today_11am = now_dt.replace(hour=11, minute=30, second=0, microsecond=0)
            today_2pm = now_dt.replace(hour=14, minute=0, second=0, microsecond=0)

            sample_bookings = [
                CalendarEvent(
                    id=str(uuid.uuid4()),
                    summary="Full Body Relaxation Massage",
                    customer_phone="+61412345678",
                    start_time=today_9am,
                    end_time=today_9am + timedelta(minutes=60),
                    status="scheduled",
                    notes="Client requested essential oils.",
                ),
                CalendarEvent(
                    id=str(uuid.uuid4()),
                    summary="Deep Tissue Massage & Consultation",
                    customer_phone="+61498765432",
                    start_time=today_11am,
                    end_time=today_11am + timedelta(minutes=45),
                    status="scheduled",
                    notes="First time client, lower back pain.",
                ),
                CalendarEvent(
                    id=str(uuid.uuid4()),
                    summary="Nuru & Scalp Care Session",
                    customer_phone="+61455512345",
                    start_time=today_2pm,
                    end_time=today_2pm + timedelta(minutes=90),
                    status="scheduled",
                    notes="Prefers quiet session.",
                ),
            ]
            db.add_all(sample_bookings)

        if Thread is not None and Message is not None and db.query(Thread).count() == 0:
            sample_thread = Thread(
                id=str(uuid.uuid4()),
                customer_phone="+61412345678",
                state="auto-reply",
                priority="medium",
                sla_due_at=datetime.utcnow() + timedelta(hours=2),
                unread_count=0,
                auto_reply_enabled=True,
            )
            db.add(sample_thread)
            sample_msg = Message(
                id=str(uuid.uuid4()),
                thread_id=sample_thread.id,
                role="customer",
                text="Hi! I would like to book a relaxation massage session for today please.",
                at=datetime.utcnow(),
            )
            db.add(sample_msg)

        db.commit()
    except Exception:
        db.rollback()
    finally:
        db.close()


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a transactional database session."""
    factory = _dyn_session_local()
    db = factory()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def db_session() -> Generator[Session, None, None]:
    """Context manager yielding a transactional database session."""
    factory = _dyn_session_local()
    db = factory()
    try:
        yield db
    finally:
        db.close()


__all__ = [
    "Base",
    "engine",
    "SessionLocal",
    "get_db",
    "db_session",
    "ensure_additive_schema",
    "init_db",
    "sqlite_connect_args",
    "set_sqlite_pragma",
]
