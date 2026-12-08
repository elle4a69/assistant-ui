"""AI Photo gallery storage and MMS attachment helper service."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import json
import os
import re
import threading
from typing import Any, Dict, List, Optional, Tuple
import uuid

try:
    from backend.core.config import DATA_DIR
    from backend.core.utils import _dyn
except ImportError:
    from core.config import DATA_DIR
    from core.utils import _dyn

MAX_AI_PHOTO_BYTES = 1_500_000  # 1.5 MB carrier MMS limit
_AI_PHOTO_LOCK = threading.Lock()
_SAFE_FILENAME_RE = re.compile(r"^ai_photo_[A-Za-z0-9_-]+\.(jpg|png|webp)$")
_VALID_PHOTO_ID = re.compile(r"^[A-Za-z0-9_-]+$")
_IMAGE_SIGNATURES = {
    b"\xff\xd8\xff": ("jpg", "image/jpeg"),
    b"\x89PNG\r\n\x1a\n": ("png", "image/png"),
}


def detect_ai_photo_image(data: bytes) -> Optional[Tuple[str, str]]:
    """Detect JPEG, PNG, or WebP from magic bytes only."""
    for signature, image_type in _IMAGE_SIGNATURES.items():
        if data.startswith(signature):
            return image_type
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return None


def _paths() -> Tuple[str, str]:
    data_dir = _dyn("DATA_DIR", DATA_DIR)
    photos_dir = os.path.join(data_dir, "ai_photos")
    index_path = os.path.join(data_dir, "ai_photos.json")
    return photos_dir, index_path


def _read_index_unlocked(photos_dir: str, index_path: str) -> List[Dict[str, Any]]:
    if not os.path.isfile(index_path):
        return []
    try:
        with open(index_path, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return []
    if not isinstance(raw, list):
        return []
    valid: List[Dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        photo_id = str(item.get("id") or "").strip()
        filename = str(item.get("filename") or "").strip()
        if not photo_id or not _SAFE_FILENAME_RE.match(filename):
            continue
        if not os.path.isfile(os.path.join(photos_dir, filename)):
            continue
        valid.append({
            "id": photo_id,
            "filename": filename,
            "mediaType": str(item.get("mediaType") or "image/jpeg"),
            "label": str(item.get("label") or ""),
            "okToShare": True if item.get("okToShare") is None else bool(item.get("okToShare")),
            "createdAt": str(item.get("createdAt") or ""),
            "sizeBytes": int(item.get("sizeBytes") or 0),
            "url": f"/api/settings/ai-photos/{photo_id}/file",
        })
    return valid


def _write_bytes_atomic(dest_path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    tmp_path = f"{dest_path}.{uuid.uuid4().hex}.tmp"
    with open(tmp_path, "wb") as handle:
        handle.write(data)
    os.replace(tmp_path, dest_path)


def _write_json_atomic(dest_path: str, payload: List[Dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    tmp_path = f"{dest_path}.{uuid.uuid4().hex}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
    os.replace(tmp_path, dest_path)


def load_ai_photos(shareable_only: bool = False) -> List[Dict[str, Any]]:
    """Return saved AI photo metadata entries, optionally filtered to shareable ones."""
    with _AI_PHOTO_LOCK:
        photos_dir, index_path = _paths()
        items = _read_index_unlocked(photos_dir, index_path)
        if shareable_only:
            items = [p for p in items if p.get("okToShare", True)]
        return items


def save_ai_photo(data: bytes, label: str = "", ok_to_share: bool = True) -> Dict[str, Any]:
    """Validate image bytes and store photo + index entry atomically."""
    if len(data) > MAX_AI_PHOTO_BYTES:
        raise ValueError("Image exceeds 1.5 MB MMS limit.")
    detected = detect_ai_photo_image(data)
    if not detected:
        raise ValueError("Unsupported image format. Use JPEG, PNG, or WebP.")

    ext, media_type = detected
    photo_id = uuid.uuid4().hex[:12]
    filename = f"ai_photo_{photo_id}.{ext}"
    clean_label = str(label or "").strip()[:120]
    entry: Dict[str, Any] = {
        "id": photo_id,
        "filename": filename,
        "mediaType": media_type,
        "label": clean_label,
        "okToShare": bool(ok_to_share),
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "sizeBytes": len(data),
        "url": f"/api/settings/ai-photos/{photo_id}/file",
    }

    with _AI_PHOTO_LOCK:
        photos_dir, index_path = _paths()
        dest_path = os.path.join(photos_dir, filename)
        current = _read_index_unlocked(photos_dir, index_path)
        _write_bytes_atomic(dest_path, data)
        try:
            _write_json_atomic(index_path, [*current, entry])
        except OSError:
            if os.path.isfile(dest_path):
                try:
                    os.unlink(dest_path)
                except OSError:
                    pass
            raise
    return entry


def update_ai_photo(
    photo_id: str,
    *,
    label: Optional[str] = None,
    ok_to_share: Optional[bool] = None,
) -> Optional[Dict[str, Any]]:
    """Update label and/or okToShare for an existing AI photo."""
    target_id = str(photo_id or "").strip()
    with _AI_PHOTO_LOCK:
        if label is None and ok_to_share is None:
            raise ValueError("At least one field (label or okToShare) must be provided.")
        if not target_id or not _VALID_PHOTO_ID.match(target_id):
            return None
        photos_dir, index_path = _paths()
        current = _read_index_unlocked(photos_dir, index_path)
        for item in current:
            if item["id"] == target_id:
                if label is not None:
                    item["label"] = str(label).strip()[:120]
                if ok_to_share is not None:
                    item["okToShare"] = bool(ok_to_share)
                _write_json_atomic(index_path, current)
                return dict(item)
        return None


def delete_ai_photo(photo_id: str) -> bool:
    """Remove photo from index and delete its file on disk."""
    target_id = str(photo_id or "").strip()
    if not target_id:
        return False
    with _AI_PHOTO_LOCK:
        photos_dir, index_path = _paths()
        current = _read_index_unlocked(photos_dir, index_path)
        remaining: List[Dict[str, Any]] = []
        removed: Optional[Dict[str, Any]] = None
        for item in current:
            if item["id"] == target_id and removed is None:
                removed = item
            else:
                remaining.append(item)
        if removed is None:
            return False
        _write_json_atomic(index_path, remaining)
        file_path = os.path.join(photos_dir, removed["filename"])
        if os.path.isfile(file_path):
            try:
                os.unlink(file_path)
            except OSError:
                pass
        return True


def get_ai_photo_meta(photo_id: str) -> Optional[Dict[str, Any]]:
    """Return index metadata for a photo_id if present."""
    target_id = str(photo_id or "").strip()
    if not target_id:
        return None
    for item in load_ai_photos():
        if item["id"] == target_id:
            return item
    return None


def get_ai_photo_file_path(photo_id: str) -> Optional[str]:
    """Resolve the on-disk file path strictly from ai_photos.json."""
    target_id = str(photo_id or "").strip()
    if not target_id:
        return None
    with _AI_PHOTO_LOCK:
        photos_dir, index_path = _paths()
        for item in _read_index_unlocked(photos_dir, index_path):
            if item["id"] == target_id:
                candidate = os.path.join(photos_dir, item["filename"])
                if os.path.isfile(candidate):
                    return candidate
                return None
    return None


def load_ai_photo_attachments(photo_ids: List[str]) -> List[Dict[str, str]]:
    """Load and Base64-encode MMS attachments for the requested photo IDs."""
    attachments: List[Dict[str, str]] = []
    seen: set[str] = set()
    with _AI_PHOTO_LOCK:
        photos_dir, index_path = _paths()
        by_id = {item["id"]: item for item in _read_index_unlocked(photos_dir, index_path)}
        for raw_id in photo_ids:
            pid = str(raw_id or "").strip()
            if not pid or pid in seen:
                continue
            item = by_id.get(pid)
            if not item or not item.get("okToShare", True):
                continue
            file_path = os.path.join(photos_dir, item["filename"])
            if not os.path.isfile(file_path):
                continue
            with open(file_path, "rb") as handle:
                raw_bytes = handle.read()
            seen.add(pid)
            attachments.append({
                "contentType": item["mediaType"],
                "name": item["filename"],
                "data": base64.b64encode(raw_bytes).decode("ascii"),
            })
    return attachments


__all__ = [
    "MAX_AI_PHOTO_BYTES",
    "detect_ai_photo_image",
    "load_ai_photos",
    "save_ai_photo",
    "update_ai_photo",
    "delete_ai_photo",
    "get_ai_photo_meta",
    "get_ai_photo_file_path",
    "load_ai_photo_attachments",
]
