"""Per-user long-term memory for Rachel and isolated Assistant thread scoping."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

try:
    from backend.models.domain import AppointmentAssistantMessage, RachelMemory
    from backend.services.user_service import redact_phone_numbers
except ImportError:
    from models.domain import AppointmentAssistantMessage, RachelMemory
    from services.user_service import redact_phone_numbers

logger = logging.getLogger(__name__)

TEST_USER_THREAD_PREFIX = "test_user:"


def normalize_memory_username(username: Optional[str]) -> str:
    """Normalize a username for strict per-user memory isolation."""
    return str(username or "").strip().lower()


def resolve_thread_scope(username: Optional[str], *, is_test_user: bool = False) -> Optional[str]:
    """Return an isolated threadScope for test users, or None for shared Tori/Admin live thread."""
    if not is_test_user:
        return None
    norm = normalize_memory_username(username)
    if not norm:
        return None
    return f"{TEST_USER_THREAD_PREFIX}{norm}"


def extract_message_thread_scope(metadata_json: Optional[str]) -> Optional[str]:
    """Extract threadScope from AppointmentAssistantMessage.metadata_json if present."""
    if not metadata_json:
        return None
    try:
        parsed = json.loads(metadata_json)
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    raw = parsed.get("threadScope")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def message_matches_thread_scope(metadata_json: Optional[str], thread_scope: Optional[str]) -> bool:
    """Return True iff an AppointmentAssistantMessage belongs to the caller's thread scope.

    - Isolated test users (`thread_scope == "test_user:<username>"`) see ONLY their own messages.
    - Tori and Admin (`thread_scope is None`) share the live thread and NEVER see `test_user:*` rows.
    """
    row_scope = extract_message_thread_scope(metadata_json)
    if thread_scope:
        return row_scope == thread_scope
    return not (isinstance(row_scope, str) and row_scope.startswith(TEST_USER_THREAD_PREFIX))


def load_rachel_memories(
    db: Session,
    username: str,
    *,
    limit: int = 50,
) -> List[RachelMemory]:
    """Load active long-term memories strictly for `username`."""
    norm_user = normalize_memory_username(username)
    if not norm_user:
        return []
    clamped = max(1, min(100, int(limit or 50)))
    return (
        db.query(RachelMemory)
        .filter(
            RachelMemory.username == norm_user,
            RachelMemory.active.is_(True),
        )
        .order_by(RachelMemory.updated_at.desc(), RachelMemory.id.desc())
        .limit(clamped)
        .all()
    )


def save_rachel_memory(
    db: Session,
    username: str,
    content: str,
    *,
    category: str = "personal",
    redact_phones: bool = True,
) -> Optional[RachelMemory]:
    """Save a deduplicated long-term memory strictly scoped to `username`."""
    norm_user = normalize_memory_username(username)
    if not norm_user:
        raise ValueError("Cannot save Rachel memory without a valid username.")
    cleaned = str(content or "").strip()
    if redact_phones:
        cleaned = redact_phone_numbers(cleaned).strip()
    if not cleaned:
        return None
    cleaned = cleaned[:500]
    norm_category = str(category or "personal").strip().lower()[:40] or "personal"
    now = datetime.utcnow()

    existing_rows = (
        db.query(RachelMemory)
        .filter(
            RachelMemory.username == norm_user,
            RachelMemory.active.is_(True),
        )
        .all()
    )
    lower_cleaned = cleaned.lower()
    for existing in existing_rows:
        if (existing.content or "").strip().lower() == lower_cleaned:
            existing.category = norm_category
            existing.updated_at = now
            db.commit()
            db.refresh(existing)
            return existing

    row = RachelMemory(
        username=norm_user,
        category=norm_category,
        content=cleaned,
        active=True,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def forget_rachel_memory(
    db: Session,
    username: str,
    *,
    query: Optional[str] = None,
    memory_id: Optional[int] = None,
) -> int:
    """Soft-delete matching active memories strictly for `username`. Returns count forgotten."""
    norm_user = normalize_memory_username(username)
    if not norm_user:
        return 0
    now = datetime.utcnow()
    q = db.query(RachelMemory).filter(
        RachelMemory.username == norm_user,
        RachelMemory.active.is_(True),
    )

    if memory_id is not None:
        row = q.filter(RachelMemory.id == int(memory_id)).first()
        if not row:
            return 0
        row.active = False
        row.updated_at = now
        db.commit()
        return 1

    clean_query = str(query or "").strip().lower()
    if not clean_query:
        return 0

    rows = q.all()
    query_tokens = [tok for tok in clean_query.split() if len(tok) >= 3]
    forgotten = 0
    for row in rows:
        haystack = f"{row.category or ''} {row.content or ''}".lower()
        matched = clean_query in haystack or (
            bool(query_tokens) and all(tok in haystack for tok in query_tokens)
        )
        if matched:
            row.active = False
            row.updated_at = now
            forgotten += 1

    if forgotten:
        db.commit()
    return forgotten


def format_rachel_memories_for_prompt(
    db: Session,
    username: str,
    *,
    limit: int = 50,
    max_chars: int = 3000,
) -> str:
    """Format active per-user memories into a bounded prompt section."""
    rows = load_rachel_memories(db, username, limit=limit)
    if not rows:
        return ""
    lines: List[str] = [f"LONG-TERM MEMORY FOR {normalize_memory_username(username)}:"]
    used = len(lines[0])
    for row in rows:
        entry = f"- [{row.category}] {row.content}"
        if used + len(entry) + 1 > max_chars:
            break
        lines.append(entry)
        used += len(entry) + 1
    return "\n".join(lines) if len(lines) > 1 else ""


def format_recent_assistant_messages_for_prompt(
    db: Session,
    *,
    thread_scope: Optional[str] = None,
    limit: int = 10,
    max_chars: int = 2000,
) -> str:
    """Format the last `limit` Assistant messages in the caller's thread scope for prompt context."""
    clamped = max(1, min(25, int(limit or 10)))
    batch_limit = max(clamped * 5, 100)
    raw_rows = (
        db.query(AppointmentAssistantMessage)
        .order_by(AppointmentAssistantMessage.created_at.desc(), AppointmentAssistantMessage.id.desc())
        .limit(batch_limit)
        .all()
    )
    matched = [
        row for row in raw_rows
        if message_matches_thread_scope(row.metadata_json, thread_scope)
    ][:clamped]
    if not matched:
        return ""
    matched.reverse()
    lines: List[str] = ["RECENT ASSISTANT CONVERSATION:"]
    used = len(lines[0])
    for row in matched:
        sender = (row.sender or "assistant").strip().lower()
        body = redact_phone_numbers(row.text or "").strip().replace("\n", " ")
        if not body:
            continue
        entry = f"- {sender}: {body[:240]}"
        if used + len(entry) + 1 > max_chars:
            break
        lines.append(entry)
        used += len(entry) + 1
    return "\n".join(lines) if len(lines) > 1 else ""


__all__ = [
    "TEST_USER_THREAD_PREFIX",
    "normalize_memory_username",
    "resolve_thread_scope",
    "extract_message_thread_scope",
    "message_matches_thread_scope",
    "load_rachel_memories",
    "save_rachel_memory",
    "forget_rachel_memory",
    "format_rachel_memories_for_prompt",
    "format_recent_assistant_messages_for_prompt",
]
