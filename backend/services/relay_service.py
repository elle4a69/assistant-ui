"""Outbound SMS relay service.

Handles:
- Android Gateway wake-up doorbell trigger (with 10s debounce)
- Stranded outbound queue monitor worker (every 15s)
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

try:
    from backend import mobilemessage_service
    from backend.core.database import SessionLocal
    from backend.core.utils import _dyn
    from backend.models.domain import Message, OutboundQueueMessage, Thread, ThreadEvent
    from backend.services import notification_service
except ImportError:
    import mobilemessage_service
    from core.database import SessionLocal
    from core.utils import _dyn
    from models.domain import Message, OutboundQueueMessage, Thread, ThreadEvent
    from services import notification_service


# Timestamp of the last gateway wake-up trigger
last_wakeup_sent_at: Optional[datetime] = None
_wakeup_lock = threading.Lock()


def _fire_http_ping(url: str) -> None:
    """Non-blocking HTTP request to ping the gateway wakeup URL."""
    try:
        parsed = urllib.parse.urlsplit(url)
        username = parsed.username or os.getenv("ANDROID_GATEWAY_WAKEUP_USER")
        password = parsed.password or os.getenv("ANDROID_GATEWAY_WAKEUP_PASSWORD")

        # Strip credentials from netloc for clean request URL
        if parsed.username or parsed.password:
            netloc = parsed.hostname or ""
            if parsed.port:
                netloc += f":{parsed.port}"
            target_url = urllib.parse.urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))
        else:
            target_url = url

        headers = {
            "Content-Type": "application/json",
            "User-Agent": "AssistantUI-Relay-Doorbell/1.0",
        }

        bearer_token = os.getenv("ANDROID_GATEWAY_TOKEN", "").strip()
        if bearer_token:
            headers["Authorization"] = f"Bearer {bearer_token}"
        elif username and password:
            token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {token}"
        elif username:
            token = base64.b64encode(f"{username}:".encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {token}"

        phone = os.getenv("ANDROID_GATEWAY_WAKEUP_PHONE", "").strip()
        path = parsed.path.rstrip("/")
        if phone or path.endswith("/message"):
            target_phone = phone if phone else "+61436281573"
            msg = os.getenv("ANDROID_GATEWAY_WAKEUP_MESSAGE", "DOORBELL PING from Android Gateway")
            payload = {
                "message": msg,
                "phoneNumbers": [target_phone],
            }
            body = json.dumps(payload).encode("utf-8")
        else:
            body = b"{}"

        req = urllib.request.Request(
            target_url,
            data=body,
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            logger.info("Gateway wake-up response: %s", resp.status)
    except urllib.error.HTTPError as e:
        if e.code == 405:
            try:
                get_headers = {"User-Agent": "AssistantUI-Relay-Doorbell/1.0"}
                if "Authorization" in headers:
                    get_headers["Authorization"] = headers["Authorization"]
                get_req = urllib.request.Request(target_url, headers=get_headers)
                with urllib.request.urlopen(get_req, timeout=5) as resp:
                    logger.info("Gateway wake-up GET fallback response: %s", resp.status)
            except Exception as inner_e:
                logger.warning("Gateway wake-up GET fallback failed: %s", inner_e)
        else:
            logger.warning("Gateway wake-up HTTP error: %s", e)
    except Exception as e:
        logger.warning("Gateway wake-up ping failed: %s", e)


_target_wakeup_cooldowns: Dict[str, datetime] = {}


def trigger_gateway_wakeup(
    force: bool = False,
    target_key: Optional[str] = None,
    cooldown_seconds: Optional[float] = None,
) -> bool:
    """Trigger the Android Gateway wake-up doorbell with anti-spam / anti-loop protection.

    Enforces a strict 15-30 second debouncing cooldown (default 15s).
    Under no circumstances can doorbell pings fire in rapid succession for the same target.
    """
    global last_wakeup_sent_at
    now = datetime.utcnow()

    if cooldown_seconds is None:
        try:
            cooldown_seconds = float(os.getenv("GATEWAY_WAKEUP_COOLDOWN_SECONDS", "15.0"))
        except (ValueError, TypeError):
            cooldown_seconds = 15.0

    with _wakeup_lock:
        # Check target-specific cooldown if target_key provided
        if target_key:
            last_target = _target_wakeup_cooldowns.get(target_key)
            if last_target is not None:
                target_elapsed = (now - last_target).total_seconds()
                if target_elapsed < cooldown_seconds:
                    logger.debug(
                        "Gateway wake-up debounced for target %s (elapsed %.1fs < %.1fs)",
                        target_key,
                        target_elapsed,
                        cooldown_seconds,
                    )
                    return False
            _target_wakeup_cooldowns[target_key] = now

        # General debouncing check
        if not force and last_wakeup_sent_at is not None:
            elapsed = (now - last_wakeup_sent_at).total_seconds()
            if elapsed < cooldown_seconds:
                logger.debug(
                    "Gateway wake-up debounced (elapsed %.1fs < %.1fs)",
                    elapsed,
                    cooldown_seconds,
                )
                return False

        last_wakeup_sent_at = now

    url = os.getenv("ANDROID_GATEWAY_WAKEUP_URL", "").strip()
    if url:
        logger.info("Triggering Android gateway wake-up at %s (force=%s, target=%s)", url, force, target_key)
        threading.Thread(target=_fire_http_ping, args=(url,), daemon=True).start()
        return True

    logger.debug("No ANDROID_GATEWAY_WAKEUP_URL configured; skipping wake-up ping.")
    return False


def check_stranded_and_retry_caps(db: Session) -> int:
    """Process queue item retry caps and rescue stranded pending messages."""
    outbound_cls = _dyn("OutboundQueueMessage", OutboundQueueMessage)

    # Queue Item Retry Cap: Messages retried >= 3 times are moved to 'failed' status
    if hasattr(outbound_cls, "retry_count"):
        failed_messages = (
            db.query(outbound_cls)
            .filter(
                outbound_cls.status == "pending",
                outbound_cls.retry_count >= 3,
            )
            .all()
        )
        if failed_messages:
            for fm in failed_messages:
                fm.status = "failed"
                logger.warning(
                    "[Queue Failure Isolation] Message %s exceeded retry cap (3); marked as failed.",
                    fm.id,
                )
            db.commit()

    cutoff = datetime.utcnow() - timedelta(seconds=60)
    stranded_count = (
        db.query(outbound_cls)
        .filter(
            outbound_cls.status == "pending",
            outbound_cls.created_at <= cutoff,
        )
        .count()
    )
    if stranded_count > 0:
        logger.warning(
            "Found %d stranded pending outbound message(s); triggering gateway wake-up.",
            stranded_count,
        )
        trigger_gateway_wakeup(force=False, target_key="stranded_watchdog", cooldown_seconds=120.0)
    return stranded_count


def _is_non_message_wakeup_url(raw_url: str) -> bool:
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return False
    try:
        path = urllib.parse.urlsplit(cleaned).path.rstrip("/").lower()
    except Exception:
        path = cleaned.rstrip("/").lower()
    return not path.endswith("/message")


def process_pending_gateway_messages(db: Any) -> int:
    """Poll Android SMS Gateway for messages stuck in pending state and update/alert accordingly."""
    now = datetime.utcnow()
    cutoff_24h = now - timedelta(hours=24)
    pending_messages = (
        db.query(Message)
        .filter(
            Message.delivery_status == "pending",
            Message.gateway_message_id.isnot(None),
            Message.at >= cutoff_24h,
        )
        .order_by(Message.at.asc())
        .limit(50)
        .all()
    )
    if not pending_messages:
        return 0

    status_fn = _dyn("get_android_gateway_message_status", mobilemessage_service.get_android_gateway_message_status)
    wakeup_url = os.getenv("ANDROID_GATEWAY_WAKEUP_URL", "").strip()
    allow_wakeup = _is_non_message_wakeup_url(wakeup_url)

    updated = 0
    for msg in pending_messages:
        gw_id = str(getattr(msg, "gateway_message_id", "") or "").strip()
        if not gw_id:
            continue
        status_res = status_fn(gw_id)
        if not isinstance(status_res, dict) or not status_res.get("ok"):
            continue

        state = str(status_res.get("state") or "").strip().lower()
        if state in {"sent", "delivered", "processed"}:
            msg.delivery_status = state
            updated += 1
        elif state in {"failed", "cancelled"}:
            msg.delivery_status = state
            thread = db.query(Thread).filter(Thread.id == msg.thread_id).first()
            if thread:
                thread.state = "needs-review"
                thread.updated_at = now
            db.add(ThreadEvent(
                id=str(uuid.uuid4()),
                thread_id=msg.thread_id,
                type="sms-delivery-failed",
                agent_id="system",
                meta=json.dumps({
                    "message_id": msg.id,
                    "gateway_message_id": gw_id,
                    "state": state,
                }),
                at=now,
            ))
            notification_service.send_notification(
                notification_type="sms_delivery_failed",
                title="SMS Delivery Failed",
                message=f"Outbound SMS {state} on gateway (message {msg.id}).",
                click_url=notification_service.build_notification_url("/chat", thread=msg.thread_id),
                priority=5,
                dedupe_key=f"sms-delivery-failed:{msg.id}",
            )
            updated += 1
        elif state == "pending":
            age_seconds = (now - msg.at).total_seconds() if msg.at else 0.0
            if age_seconds > 600:
                msg.delivery_status = "stalled"
                notification_service.send_notification(
                    notification_type="sms_stalled",
                    title="SMS Delivery Stalled",
                    message=f"Outbound SMS has been pending on gateway for over 10 minutes (message {msg.id}).",
                    click_url=notification_service.build_notification_url("/chat", thread=msg.thread_id),
                    priority=4,
                    dedupe_key=f"sms-stalled:{msg.id}",
                )
                updated += 1
            elif age_seconds > 30 and allow_wakeup:
                trigger_gateway_wakeup(
                    force=False,
                    target_key=f"pending_sms:{msg.id}",
                    cooldown_seconds=120.0,
                )

    if updated > 0:
        db.commit()
    return updated


def _run_pending_gateway_poll_sync() -> int:
    session_factory = _dyn("SessionLocal", SessionLocal)
    db = session_factory()
    try:
        return process_pending_gateway_messages(db)
    finally:
        db.close()


async def start_stranded_relay_worker() -> None:
    """Background worker that runs every 15s, caps failed retries, and rescues stranded messages."""
    logger.info("Stranded relay worker started.")
    while True:
        try:
            session_factory = _dyn("SessionLocal", SessionLocal)
            db = session_factory()
            try:
                check_stranded_and_retry_caps(db)
            finally:
                db.close()
            await asyncio.to_thread(_run_pending_gateway_poll_sync)
            await asyncio.sleep(15)
        except asyncio.CancelledError:
            logger.info("Stranded relay worker cancelled.")
            break
        except Exception as e:
            logger.error("Error in stranded relay worker: %s", e, exc_info=True)
            await asyncio.sleep(15)


async def start_gateway_heartbeat_worker(interval_seconds: int = 1800) -> None:
    """Background worker that periodically checks Android Gateway health every 30 mins."""
    env_interval = os.getenv("GATEWAY_HEARTBEAT_INTERVAL_SECONDS")
    if env_interval:
        try:
            interval_seconds = int(env_interval)
        except (ValueError, TypeError):
            pass

    logger.info("Gateway heartbeat monitor worker started (interval=%ds).", interval_seconds)
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            raw_url = os.getenv("ANDROID_GATEWAY_WAKEUP_URL", "").strip()
            if not raw_url:
                continue

            parsed = urllib.parse.urlsplit(raw_url)
            username = parsed.username or os.getenv("ANDROID_GATEWAY_WAKEUP_USER")
            password = parsed.password or os.getenv("ANDROID_GATEWAY_WAKEUP_PASSWORD")

            if parsed.username or parsed.password:
                netloc = parsed.hostname or ""
                if parsed.port:
                    netloc += f":{parsed.port}"
                target_url = urllib.parse.urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))
            else:
                target_url = raw_url

            headers = {
                "User-Agent": "AssistantUI-Relay-Heartbeat/1.0",
            }
            bearer_token = os.getenv("ANDROID_GATEWAY_TOKEN", "").strip()
            if bearer_token:
                headers["Authorization"] = f"Bearer {bearer_token}"
            elif username and password:
                token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
                headers["Authorization"] = f"Basic {token}"
            elif username:
                token = base64.b64encode(f"{username}:".encode("utf-8")).decode("ascii")
                headers["Authorization"] = f"Basic {token}"

            req = urllib.request.Request(target_url, headers=headers, method="GET")

            loop = asyncio.get_running_loop()
            def _check():
                try:
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        return resp.status, None
                except urllib.error.HTTPError as he:
                    return he.code, None
                except Exception as ex:
                    return None, ex

            status, err = await loop.run_in_executor(None, _check)
            if status is not None:
                log_msg = f"[Gateway Heartbeat OK] Android Gateway at {target_url} responded with status {status}"
                logger.info("%s", log_msg)
                print(log_msg, flush=True)
            else:
                log_msg = f"[Gateway Heartbeat WARNING] Android Gateway at {target_url} is offline or unreachable: {err}"
                logger.warning("%s", log_msg)
                print(log_msg, flush=True)

        except asyncio.CancelledError:
            logger.info("Gateway heartbeat monitor worker cancelled.")
            break
        except Exception as e:
            logger.error("Error in gateway heartbeat worker: %s", e, exc_info=True)


__all__ = [
    "last_wakeup_sent_at",
    "trigger_gateway_wakeup",
    "process_pending_gateway_messages",
    "start_stranded_relay_worker",
    "start_gateway_heartbeat_worker",
]
