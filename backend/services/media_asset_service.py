"""Neutral media asset storage helpers for provider avatar and parking image."""

from __future__ import annotations

from datetime import datetime, timezone
import io
import json
import os
import re
from typing import Any, Dict, Optional, Tuple
import uuid

from PIL import Image, ImageOps

try:
    from backend.core.config import DATA_DIR
    from backend.core.utils import _dyn
except ImportError:
    from core.config import DATA_DIR
    from core.utils import _dyn

MAX_IMAGE_ASSET_BYTES = 5 * 1024 * 1024
MMS_MAX_TOTAL_IMAGE_BYTES = 280 * 1024
SUPPORTED_IMAGE_EXTENSIONS = ("jpg", "png", "webp")
_IMAGE_SIGNATURES: Dict[bytes, Tuple[str, str]] = {
    b"\xff\xd8\xff": ("jpg", "image/jpeg"),
    b"\x89PNG\r\n\x1a\n": ("png", "image/png"),
}
_PARKING_FILENAME_RE = re.compile(r"parking_image\.(jpg|png|webp)")
_QUICK_REPLY_SLOT_COUNT = 6
_QUICK_REPLY_FILENAME_RE = re.compile(r"quick_reply_([0-5])\.(jpg|png|webp)")
_ARRIVAL_CHAT_FILENAME_RE = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.(jpg|png|webp)")


class ImageTooLargeError(ValueError):
    """Raised when an uploaded image exceeds MAX_IMAGE_ASSET_BYTES."""


class UnsupportedImageError(ValueError):
    """Raised when uploaded bytes do not match JPEG, PNG, or WebP magic bytes."""


def detect_image_asset(data: bytes) -> Optional[Tuple[str, str]]:
    """Detect JPEG, PNG, or WebP from magic bytes only."""
    for signature, image_type in _IMAGE_SIGNATURES.items():
        if data.startswith(signature):
            return image_type
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return None


def write_bytes_atomic(dest_path: str, data: bytes) -> None:
    """Atomically write binary content to dest_path via a unique sibling temp file."""
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    tmp_path = f"{dest_path}.{uuid.uuid4().hex}.tmp"
    try:
        with open(tmp_path, "wb") as handle:
            handle.write(data)
        os.replace(tmp_path, dest_path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


def write_json_atomic(dest_path: str, payload: Dict[str, Any]) -> None:
    """Atomically write a JSON object to dest_path via a unique sibling temp file."""
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    tmp_path = f"{dest_path}.{uuid.uuid4().hex}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
        os.replace(tmp_path, dest_path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


def load_image_asset_meta(meta_path: str) -> Optional[Dict[str, Any]]:
    """Read an image asset metadata JSON file, returning None if absent or invalid."""
    if not os.path.isfile(meta_path):
        return None
    try:
        with open(meta_path, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
        if not isinstance(raw, dict):
            return None
        return raw
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None


def _parking_image_paths() -> Tuple[str, str]:
    data_dir = str(_dyn("DATA_DIR", DATA_DIR))
    static_dir = os.path.join(data_dir, "static")
    meta_path = os.path.join(data_dir, "parking_image.json")
    return static_dir, meta_path


def get_parking_image_state() -> Dict[str, Any]:
    """Return current parking image state including public URL, file path, and media type."""
    static_dir, meta_path = _parking_image_paths()
    meta = load_image_asset_meta(meta_path)
    if meta:
        filename = str(meta.get("filename") or "")
        if _PARKING_FILENAME_RE.fullmatch(filename):
            file_path = os.path.join(static_dir, filename)
            if os.path.isfile(file_path):
                updated_at = str(meta.get("updatedAt") or "").strip()
                media_type = str(meta.get("mediaType") or "").strip() or None
                url = (
                    f"/api/public/parking-image?v={updated_at}"
                    if updated_at
                    else "/api/public/parking-image"
                )
                return {
                    "hasParkingImage": True,
                    "url": url,
                    "filePath": file_path,
                    "mediaType": media_type,
                }
    return {
        "hasParkingImage": False,
        "url": "",
        "filePath": None,
        "mediaType": None,
    }


def save_parking_image(data: bytes) -> Dict[str, Any]:
    """Validate and atomically persist a parking image and its metadata."""
    if len(data) > MAX_IMAGE_ASSET_BYTES:
        raise ImageTooLargeError("Parking image must be no larger than 5 MB.")
    detected = detect_image_asset(data)
    if not detected:
        raise UnsupportedImageError("Use a JPEG, PNG, or WebP image.")

    ext, media_type = detected
    static_dir, meta_path = _parking_image_paths()
    filename = f"parking_image.{ext}"
    dest_path = os.path.join(static_dir, filename)
    previous_meta = load_image_asset_meta(meta_path)
    previous_filename = str(previous_meta.get("filename") or "") if previous_meta else ""
    updated_at = str(int(datetime.now(timezone.utc).timestamp() * 1000))

    write_bytes_atomic(dest_path, data)
    try:
        write_json_atomic(
            meta_path,
            {
                "filename": filename,
                "mediaType": media_type,
                "updatedAt": updated_at,
            },
        )
    except OSError:
        if previous_filename != filename and os.path.isfile(dest_path):
            try:
                os.unlink(dest_path)
            except OSError:
                pass
        raise

    for old_ext in SUPPORTED_IMAGE_EXTENSIONS:
        if old_ext == ext:
            continue
        old_path = os.path.join(static_dir, f"parking_image.{old_ext}")
        if os.path.isfile(old_path):
            try:
                os.unlink(old_path)
            except OSError:
                pass

    return {
        "hasParkingImage": True,
        "url": f"/api/public/parking-image?v={updated_at}",
        "filePath": dest_path,
        "mediaType": media_type,
    }


def delete_parking_image() -> Dict[str, Any]:
    """Idempotently remove any stored parking image files and metadata."""
    static_dir, meta_path = _parking_image_paths()
    meta = load_image_asset_meta(meta_path)
    if meta:
        filename = str(meta.get("filename") or "")
        if _PARKING_FILENAME_RE.fullmatch(filename):
            target_path = os.path.join(static_dir, filename)
            if os.path.isfile(target_path):
                os.unlink(target_path)
    for ext in SUPPORTED_IMAGE_EXTENSIONS:
        candidate = os.path.join(static_dir, f"parking_image.{ext}")
        if os.path.isfile(candidate):
            os.unlink(candidate)
    if os.path.isfile(meta_path):
        os.unlink(meta_path)
    return {
        "hasParkingImage": False,
        "url": "",
        "filePath": None,
        "mediaType": None,
    }


def _validate_quick_reply_slot(slot: int) -> int:
    """Validate that quick-reply slot is an integer in [0, 5]."""
    if isinstance(slot, bool) or not isinstance(slot, int) or not (0 <= slot < _QUICK_REPLY_SLOT_COUNT):
        raise ValueError("Quick-reply slot must be an integer between 0 and 5.")
    return slot


def _validate_message_id(message_id: str) -> str:
    """Validate that message_id is a canonical UUID string."""
    raw = str(message_id or "").strip()
    try:
        parsed = uuid.UUID(raw)
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("Invalid arrival chat message ID.") from exc
    canonical = str(parsed)
    if raw.lower() != canonical:
        raise ValueError("Invalid arrival chat message ID.")
    return canonical


def _validate_image_bytes(data: bytes, too_large_message: str) -> Tuple[str, str]:
    """Validate image byte size and magic-byte signature."""
    if len(data) > MAX_IMAGE_ASSET_BYTES:
        raise ImageTooLargeError(too_large_message)
    detected = detect_image_asset(data)
    if not detected:
        raise UnsupportedImageError("Use a JPEG, PNG, or WebP image.")
    return detected


def _quick_reply_image_paths(slot: int) -> Tuple[str, str]:
    _validate_quick_reply_slot(slot)
    data_dir = str(_dyn("DATA_DIR", DATA_DIR))
    static_dir = os.path.join(data_dir, "static")
    meta_path = os.path.join(data_dir, f"quick_reply_{slot}.json")
    return static_dir, meta_path


def get_quick_reply_image_state(slot: int) -> Dict[str, Any]:
    """Return current quick-reply slot image state including public URL, file path, and media type."""
    _validate_quick_reply_slot(slot)
    static_dir, meta_path = _quick_reply_image_paths(slot)
    meta = load_image_asset_meta(meta_path)
    if meta:
        filename = str(meta.get("filename") or "")
        match = _QUICK_REPLY_FILENAME_RE.fullmatch(filename)
        if match and int(match.group(1)) == slot:
            file_path = os.path.join(static_dir, filename)
            if os.path.isfile(file_path):
                updated_at = str(meta.get("updatedAt") or "").strip()
                media_type = str(meta.get("mediaType") or "").strip() or None
                url = (
                    f"/api/public/arrival-quick-reply-image/{slot}?v={updated_at}"
                    if updated_at
                    else f"/api/public/arrival-quick-reply-image/{slot}"
                )
                return {
                    "hasImage": True,
                    "url": url,
                    "filePath": file_path,
                    "mediaType": media_type,
                    "filename": filename,
                }
    return {
        "hasImage": False,
        "url": "",
        "filePath": None,
        "mediaType": None,
        "filename": None,
    }


def save_quick_reply_image(slot: int, data: bytes) -> Dict[str, Any]:
    """Validate and atomically persist a quick-reply slot image and its metadata."""
    _validate_quick_reply_slot(slot)
    ext, media_type = _validate_image_bytes(data, "Quick-reply image must be no larger than 5 MB.")
    static_dir, meta_path = _quick_reply_image_paths(slot)
    filename = f"quick_reply_{slot}.{ext}"
    dest_path = os.path.join(static_dir, filename)
    previous_meta = load_image_asset_meta(meta_path)
    previous_filename = str(previous_meta.get("filename") or "") if previous_meta else ""
    updated_at = str(int(datetime.now(timezone.utc).timestamp() * 1000))

    write_bytes_atomic(dest_path, data)
    try:
        write_json_atomic(
            meta_path,
            {
                "filename": filename,
                "mediaType": media_type,
                "updatedAt": updated_at,
            },
        )
    except OSError:
        if previous_filename != filename and os.path.isfile(dest_path):
            try:
                os.unlink(dest_path)
            except OSError:
                pass
        raise

    for old_ext in SUPPORTED_IMAGE_EXTENSIONS:
        if old_ext == ext:
            continue
        old_path = os.path.join(static_dir, f"quick_reply_{slot}.{old_ext}")
        if os.path.isfile(old_path):
            try:
                os.unlink(old_path)
            except OSError:
                pass

    return {
        "hasImage": True,
        "url": f"/api/public/arrival-quick-reply-image/{slot}?v={updated_at}",
        "filePath": dest_path,
        "mediaType": media_type,
        "filename": filename,
    }


def delete_quick_reply_image(slot: int) -> Dict[str, Any]:
    """Idempotently remove any stored quick-reply slot image files and metadata."""
    _validate_quick_reply_slot(slot)
    static_dir, meta_path = _quick_reply_image_paths(slot)
    meta = load_image_asset_meta(meta_path)
    if meta:
        filename = str(meta.get("filename") or "")
        match = _QUICK_REPLY_FILENAME_RE.fullmatch(filename)
        if match and int(match.group(1)) == slot:
            target_path = os.path.join(static_dir, filename)
            if os.path.isfile(target_path):
                os.unlink(target_path)
    for ext in SUPPORTED_IMAGE_EXTENSIONS:
        candidate = os.path.join(static_dir, f"quick_reply_{slot}.{ext}")
        if os.path.isfile(candidate):
            os.unlink(candidate)
    if os.path.isfile(meta_path):
        os.unlink(meta_path)
    return {
        "hasImage": False,
        "url": "",
        "filePath": None,
        "mediaType": None,
        "filename": None,
    }


def read_quick_reply_image_bytes(slot: int) -> Optional[Tuple[bytes, str, str]]:
    """Read raw bytes, media type, and filename for a quick-reply slot image if present."""
    state = get_quick_reply_image_state(slot)
    file_path = state.get("filePath")
    if not state.get("hasImage") or not file_path:
        return None
    try:
        with open(file_path, "rb") as handle:
            raw_bytes = handle.read()
    except OSError:
        return None
    media_type = str(state.get("mediaType") or "image/jpeg")
    filename = str(state.get("filename") or os.path.basename(file_path))
    return raw_bytes, media_type, filename


def _message_image_paths(subdir: str, message_id: str) -> Tuple[str, str, str]:
    canonical_id = _validate_message_id(message_id)
    data_dir = str(_dyn("DATA_DIR", DATA_DIR))
    image_dir = os.path.join(data_dir, "static", subdir)
    meta_path = os.path.join(image_dir, f"{canonical_id}.json")
    return canonical_id, image_dir, meta_path


def _save_message_image_snapshot(
    subdir: str,
    url_prefix: str,
    message_id: str,
    data: bytes,
    too_large_message: str = "Image must be no larger than 5 MB.",
) -> Dict[str, Any]:
    """Validate and atomically persist a message image snapshot and its metadata."""
    canonical_id, image_dir, meta_path = _message_image_paths(subdir, message_id)
    ext, media_type = _validate_image_bytes(data, too_large_message)
    filename = f"{canonical_id}.{ext}"
    dest_path = os.path.join(image_dir, filename)
    updated_at = str(int(datetime.now(timezone.utc).timestamp() * 1000))

    write_bytes_atomic(dest_path, data)
    try:
        write_json_atomic(
            meta_path,
            {
                "filename": filename,
                "mediaType": media_type,
                "updatedAt": updated_at,
            },
        )
    except OSError:
        if os.path.isfile(dest_path):
            try:
                os.unlink(dest_path)
            except OSError:
                pass
        raise

    return {
        "hasImage": True,
        "url": f"{url_prefix}/{canonical_id}",
        "filePath": dest_path,
        "mediaType": media_type,
    }


def _get_message_image_state(
    subdir: str,
    url_prefix: str,
    message_id: str,
) -> Dict[str, Any]:
    """Return message image snapshot state including URL, file path, and media type."""
    canonical_id, image_dir, meta_path = _message_image_paths(subdir, message_id)
    meta = load_image_asset_meta(meta_path)
    if meta:
        filename = str(meta.get("filename") or "")
        match = _ARRIVAL_CHAT_FILENAME_RE.fullmatch(filename)
        if match and match.group(1) == canonical_id:
            file_path = os.path.join(image_dir, filename)
            if os.path.isfile(file_path):
                media_type = str(meta.get("mediaType") or "").strip() or None
                return {
                    "hasImage": True,
                    "url": f"{url_prefix}/{canonical_id}",
                    "filePath": file_path,
                    "mediaType": media_type,
                }
    return {
        "hasImage": False,
        "url": "",
        "filePath": None,
        "mediaType": None,
    }


def save_arrival_chat_image(message_id: str, data: bytes) -> Dict[str, Any]:
    """Validate and atomically persist an arrival chat image snapshot and its metadata."""
    return _save_message_image_snapshot(
        "arrival_chat",
        "/api/public/arrival-chat-image",
        message_id,
        data,
        too_large_message="Arrival chat image must be no larger than 5 MB.",
    )


def get_arrival_chat_image_state(message_id: str) -> Dict[str, Any]:
    """Return arrival chat image snapshot state including public URL, file path, and media type."""
    return _get_message_image_state(
        "arrival_chat",
        "/api/public/arrival-chat-image",
        message_id,
    )


def save_thread_mms_image(message_id: str, data: bytes) -> Dict[str, Any]:
    """Validate and atomically persist a thread MMS image snapshot and its metadata."""
    return _save_message_image_snapshot(
        "thread_mms",
        "/api/settings/thread-mms",
        message_id,
        data,
        too_large_message="MMS image must be no larger than 5 MB.",
    )


def get_thread_mms_image_state(message_id: str) -> Dict[str, Any]:
    """Return thread MMS image snapshot state including URL, file path, and media type."""
    return _get_message_image_state(
        "thread_mms",
        "/api/settings/thread-mms",
        message_id,
    )


def optimize_mms_image_attachment(
    data: bytes,
    *,
    max_bytes: int = MMS_MAX_TOTAL_IMAGE_BYTES,
    max_dimension: int = 1280,
) -> Tuple[bytes, str, str]:
    """Resize and JPEG-compress an outbound MMS image attachment to fit within max_bytes."""
    detected = detect_image_asset(data)
    if not detected:
        raise UnsupportedImageError("Use a JPEG, PNG, or WebP image.")
    ext, media_type = detected
    if len(data) <= max_bytes:
        return data, ext, media_type

    try:
        with Image.open(io.BytesIO(data)) as raw_img:
            img = ImageOps.exif_transpose(raw_img)
            if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                rgba = img.convert("RGBA")
                rgb_img = Image.new("RGB", rgba.size, (255, 255, 255))
                rgb_img.paste(rgba, mask=rgba.split()[3])
            else:
                rgb_img = img.convert("RGB")
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise UnsupportedImageError("Unable to decode MMS image attachment.") from exc

    dims = []
    for dim in (max_dimension, 1024, 800, 640, 480, 320):
        if dim > 0 and dim <= max_dimension and dim not in dims:
            dims.append(dim)

    resampling = getattr(Image, "Resampling", Image).LANCZOS
    for target_dim in dims:
        candidate = rgb_img.copy()
        candidate.thumbnail((target_dim, target_dim), resampling)
        for quality in (85, 75, 65, 55, 45, 35):
            buf = io.BytesIO()
            candidate.save(buf, format="JPEG", quality=quality, optimize=True)
            encoded = buf.getvalue()
            if len(encoded) <= max_bytes:
                return encoded, "jpg", "image/jpeg"

    raise ImageTooLargeError(
        f"Unable to compress MMS image within {max_bytes} bytes."
    )


__all__ = [
    "MAX_IMAGE_ASSET_BYTES",
    "MMS_MAX_TOTAL_IMAGE_BYTES",
    "SUPPORTED_IMAGE_EXTENSIONS",
    "ImageTooLargeError",
    "UnsupportedImageError",
    "detect_image_asset",
    "optimize_mms_image_attachment",
    "write_bytes_atomic",
    "write_json_atomic",
    "load_image_asset_meta",
    "get_parking_image_state",
    "save_parking_image",
    "delete_parking_image",
    "get_quick_reply_image_state",
    "save_quick_reply_image",
    "delete_quick_reply_image",
    "read_quick_reply_image_bytes",
    "save_arrival_chat_image",
    "get_arrival_chat_image_state",
    "save_thread_mms_image",
    "get_thread_mms_image_state",
]
