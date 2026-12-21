"""Enable contact AI response overrides that are explicitly disabled.

Run without arguments to report how many overrides would change. Pass
``--apply`` to perform the idempotent update::

    python -m backend.maintenance.enable_contact_ai_overrides
    python -m backend.maintenance.enable_contact_ai_overrides --apply
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

try:
    from backend.core.database import SessionLocal
except ImportError:  # Support execution with backend/ as the import root.
    from core.database import SessionLocal


_DISABLED_COUNT_SQL = text(
    "SELECT COUNT(*) FROM threads WHERE auto_reply_enabled = FALSE"
)
_ENABLE_DISABLED_SQL = text(
    "UPDATE threads "
    "SET auto_reply_enabled = TRUE "
    "WHERE auto_reply_enabled = FALSE"
)


@dataclass(frozen=True)
class ContactAIOverrideReport:
    dry_run: bool
    matched: int
    changed: int
    remaining_disabled: int


def enable_disabled_contact_ai_overrides(
    db: Session,
    *,
    apply: bool = False,
) -> ContactAIOverrideReport:
    """Report or enable only explicitly false per-contact AI overrides."""
    matched = int(db.execute(_DISABLED_COUNT_SQL).scalar_one())
    if not apply:
        return ContactAIOverrideReport(
            dry_run=True,
            matched=matched,
            changed=0,
            remaining_disabled=matched,
        )

    try:
        result = db.execute(_ENABLE_DISABLED_SQL)
        remaining = int(db.execute(_DISABLED_COUNT_SQL).scalar_one())
        db.commit()
    except Exception:
        db.rollback()
        raise

    return ContactAIOverrideReport(
        dry_run=False,
        matched=matched,
        changed=max(0, int(result.rowcount or 0)),
        remaining_disabled=remaining,
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Enable explicitly disabled per-contact AI response overrides. "
            "The default is a read-only dry run."
        )
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply the update; omit for a read-only count.",
    )
    args = parser.parse_args()

    db = SessionLocal()
    try:
        report = enable_disabled_contact_ai_overrides(db, apply=args.apply)
    finally:
        db.close()

    mode = "DRY RUN" if report.dry_run else "APPLIED"
    fields = asdict(report)
    print(
        f"{mode}: matched={fields['matched']} changed={fields['changed']} "
        f"remaining_disabled={fields['remaining_disabled']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
