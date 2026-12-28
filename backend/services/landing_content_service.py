"""Server-side storage and HTML rendering for editable landing page copy."""

from __future__ import annotations

import html
import json
import logging
import os
import re
import time
from typing import Any, Dict

try:
    from backend.core.config import DATA_DIR
    from backend.core.utils import _dyn
    from backend.services.media_asset_service import write_json_atomic
except ImportError:
    from core.config import DATA_DIR
    from core.utils import _dyn
    from services.media_asset_service import write_json_atomic

logger = logging.getLogger(__name__)

DEFAULT_LANDING_CONTENT: Dict[str, str] = {
    "heroEyebrow": "Welcome to my world",
    "heroTitle": "Tori",
    "heroTagline": "Indulge yourself in your next addiction.",
    "aboutHeading": "A little about me.",
    "aboutParagraph1": (
        "I'm a 32-year-old brunette with a slim, toned figure and the kind of natural curves "
        "that feel as good as they look. I’m here for the full spectrum of experiences: the soft, "
        "affectionate girlfriend experience where we laugh, connect, and take our time… or the "
        "uninhibited porn-star energy when you want things raw, filthy, and completely unrestrained. "
        "Whether you’re craving slow, sensual intimacy or something more adventurous and high-energy, "
        "I adapt to whatever mood you’re in. Think of me as your private playground — affectionate "
        "when you need sweetness, wild when you want intensity, and always ready to explore whatever "
        "fantasy is on your mind. No pressure, no judgment, just honest chemistry and the freedom to "
        "enjoy each other exactly the way you want."
    ),
    "aboutParagraph2": (
        "I believe in creating a comfortable, unhurried space where you can completely let go of "
        "the outside world. Explore my services and schedule a time below."
    ),
    "galleryHeading": "Selected moments.",
    "galleryNote": "Photos & film",
    "bookingEyebrow": "Bookings",
    "bookingHeading": "Ready when you are.",
    "bookingIntro": (
        "Select the service you would like and pick a time. I host from a very discreet, private, "
        "secure apartment in the Box Hill area."
    ),
    "footerText": "Tori. All rights reserved.",
}

LANDING_CONTENT_KEYS = tuple(DEFAULT_LANDING_CONTENT.keys())


def _landing_content_path() -> str:
    data_dir = str(_dyn("DATA_DIR", DATA_DIR))
    return os.path.join(data_dir, "landing_content.json")


def _normalize_fields(fields: Dict[str, Any]) -> Dict[str, str]:
    if not isinstance(fields, dict):
        raise ValueError("Landing content must be a JSON object.")

    expected_keys = set(LANDING_CONTENT_KEYS)
    provided_keys = set(fields.keys())
    extra_keys = sorted(provided_keys - expected_keys)
    if extra_keys:
        raise ValueError(f"Unexpected landing content field(s): {', '.join(extra_keys)}")
    missing_keys = sorted(expected_keys - provided_keys)
    if missing_keys:
        raise ValueError(f"Missing landing content field(s): {', '.join(missing_keys)}")

    normalized: Dict[str, str] = {}
    for key in LANDING_CONTENT_KEYS:
        raw_value = fields[key]
        if not isinstance(raw_value, str):
            raise ValueError(f"Landing content field '{key}' must be a string.")
        cleaned = raw_value.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not cleaned:
            raise ValueError(f"Landing content field '{key}' cannot be empty.")
        normalized[key] = cleaned
    return normalized


def load_landing_content_state() -> Dict[str, Any]:
    """Load persisted landing page text or return defaults when no override file exists.

    Fails closed (raises RuntimeError) if landing_content.json exists but is unreadable,
    malformed JSON, or has invalid structure/types.
    """
    path = _landing_content_path()
    if not os.path.exists(path):
        return {
            "content": dict(DEFAULT_LANDING_CONTENT),
            "defaults": dict(DEFAULT_LANDING_CONTENT),
            "isCustom": False,
            "updatedAt": None,
        }

    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        logger.error("Failed to read landing content file %s: %s", path, exc)
        raise RuntimeError(f"Landing content file is unreadable or corrupt: {exc}") from exc

    if not isinstance(raw, dict):
        logger.error("Invalid landing content root type in %s: %s", path, type(raw).__name__)
        raise RuntimeError("Landing content file has invalid root structure.")

    raw_content = raw.get("content")
    if not isinstance(raw_content, dict):
        logger.error("Invalid landing content 'content' section in %s", path)
        raise RuntimeError("Landing content file is missing a valid 'content' object.")

    try:
        validated_content = _normalize_fields(raw_content)
    except ValueError as exc:
        logger.error("Invalid landing content fields in %s: %s", path, exc)
        raise RuntimeError(f"Landing content file contains invalid data: {exc}") from exc

    updated_at = raw.get("updatedAt")
    if updated_at is not None and not isinstance(updated_at, str):
        logger.error("Invalid landing content 'updatedAt' type in %s", path)
        raise RuntimeError("Landing content file has an invalid 'updatedAt' field.")

    return {
        "content": validated_content,
        "defaults": dict(DEFAULT_LANDING_CONTENT),
        "isCustom": True,
        "updatedAt": updated_at,
    }


def save_landing_content(fields: Dict[str, str]) -> Dict[str, Any]:
    """Validate, normalize, and atomically persist custom landing page copy."""
    normalized = _normalize_fields(fields)
    updated_at = str(int(time.time() * 1000))
    path = _landing_content_path()
    write_json_atomic(
        path,
        {
            "content": normalized,
            "updatedAt": updated_at,
        },
    )
    return {
        "content": normalized,
        "defaults": dict(DEFAULT_LANDING_CONTENT),
        "isCustom": True,
        "updatedAt": updated_at,
    }


def reset_landing_content() -> Dict[str, Any]:
    """Remove persisted custom landing page copy and return default state."""
    path = _landing_content_path()
    if os.path.exists(path):
        os.unlink(path)
    return {
        "content": dict(DEFAULT_LANDING_CONTENT),
        "defaults": dict(DEFAULT_LANDING_CONTENT),
        "isCustom": False,
        "updatedAt": None,
    }


def render_landing_html(template_html: str, content: Dict[str, str], *, is_admin: bool) -> str:
    """Inject escaped landing content into data-landing-field elements and optional admin editor script."""
    rendered = template_html
    for key, value in content.items():
        escaped = html.escape(str(value), quote=False)
        pattern = re.compile(
            rf'(?P<open><(?P<tag>[a-zA-Z0-9]+)\b[^>]*\bdata-landing-field="{re.escape(key)}"[^>]*>)'
            rf"(?P<body>.*?)"
            rf"(?P<close></(?P=tag)>)",
            re.DOTALL,
        )
        rendered = pattern.sub(
            lambda match, text=escaped: f"{match.group('open')}{text}{match.group('close')}",
            rendered,
            count=1,
        )

    if is_admin:
        editor_tag = '  <script defer src="/landing-editor.js"></script>\n'
        rendered = re.sub(
            r"(?i)</body>",
            lambda match: f"{editor_tag}{match.group(0)}",
            rendered,
            count=1,
        )

    return rendered


__all__ = [
    "DEFAULT_LANDING_CONTENT",
    "LANDING_CONTENT_KEYS",
    "load_landing_content_state",
    "save_landing_content",
    "reset_landing_content",
    "render_landing_html",
]
