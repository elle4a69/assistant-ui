from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend.maintenance.enable_contact_ai_overrides import (
    enable_disabled_contact_ai_overrides,
)


def _database():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        # Keep the override nullable here to cover legacy/unset values even
        # though newly-created application rows default to enabled.
        connection.execute(text("""
            CREATE TABLE threads (
                id VARCHAR PRIMARY KEY,
                auto_reply_enabled BOOLEAN,
                routing VARCHAR NOT NULL,
                state VARCHAR NOT NULL
            )
        """))
        connection.execute(text("""
            CREATE TABLE messages (
                id VARCHAR PRIMARY KEY,
                thread_id VARCHAR NOT NULL,
                text VARCHAR NOT NULL
            )
        """))
        connection.execute(text("""
            INSERT INTO threads (id, auto_reply_enabled, routing, state) VALUES
                ('disabled', FALSE, 'primary', 'auto-reply'),
                ('enabled', TRUE, 'secondary', 'resolved'),
                ('unset', NULL, 'primary', 'taken-over')
        """))
        connection.execute(text("""
            INSERT INTO messages (id, thread_id, text)
            VALUES ('message-1', 'disabled', 'unchanged')
        """))
    return engine, sessionmaker(bind=engine)


def _snapshot(session_factory):
    with session_factory() as db:
        threads = db.execute(text("""
            SELECT id, auto_reply_enabled, routing, state
            FROM threads ORDER BY id
        """)).all()
        messages = db.execute(text("""
            SELECT id, thread_id, text FROM messages ORDER BY id
        """)).all()
    return threads, messages


def test_dry_run_reports_without_mutating_any_records():
    _engine, session_factory = _database()
    before = _snapshot(session_factory)

    with session_factory() as db:
        report = enable_disabled_contact_ai_overrides(db)

    assert report.dry_run is True
    assert report.matched == 1
    assert report.changed == 0
    assert report.remaining_disabled == 1
    assert _snapshot(session_factory) == before


def test_apply_changes_only_explicitly_disabled_override_and_is_idempotent():
    _engine, session_factory = _database()

    with session_factory() as db:
        first = enable_disabled_contact_ai_overrides(db, apply=True)

    assert first.dry_run is False
    assert first.matched == 1
    assert first.changed == 1
    assert first.remaining_disabled == 0

    threads, messages = _snapshot(session_factory)
    assert threads == [
        ("disabled", 1, "primary", "auto-reply"),
        ("enabled", 1, "secondary", "resolved"),
        ("unset", None, "primary", "taken-over"),
    ]
    assert messages == [("message-1", "disabled", "unchanged")]

    before_second_run = (threads, messages)
    with session_factory() as db:
        second = enable_disabled_contact_ai_overrides(db, apply=True)

    assert second.matched == 0
    assert second.changed == 0
    assert second.remaining_disabled == 0
    assert _snapshot(session_factory) == before_second_run
