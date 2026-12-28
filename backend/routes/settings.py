"""Settings, business variables, line profiles, and configurations routes."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import os
import re
from typing import Any, Dict, List, Optional, Literal
import uuid

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

try:
    from backend.core.config import (
        BUSINESS_VARIABLES_PATH, LINE_PROFILES_PATH,
        FIRST_CONTACT_AUTORESPONDER_PATH, WORKING_HOURS_PATH, AVAILABILITY_CONFIG_PATH,
        FIRST_CONTACT_ACCOUNT_KEYS, BASE_DIR, DATA_DIR,
        PROMPTS_DIR, MESSAGE_UI_SETTINGS_PATH, DOTENV_AVAILABLE,
        AUTO_REPLY_GLOBAL_ENABLED, AUTH_PASSWORD, AUTH_USERNAME,
    )
    from backend.core.constants import QUICK_REPLY_DEFAULT_LABELS
    from backend.core.database import get_db
    from backend.core.state import _quick_replies_lock, OUTBOUND_SMS_SEND_LOCK, TRAINING_MODE_ENABLED
    from backend.core.clients import (
        load_line_profiles, save_line_profiles, get_line_profile,
        canonical_phone_number, mobilemessage_service, OPENAI_AVAILABLE,
        OpenAI, openai_client,
    )
    from backend.core.utils import format_dt
    from backend.curator.sanitizer import RESERVED_TEMPLATE_VARIABLES
    from backend.models.domain import BlockedContact, Thread, Message, ThreadEvent
    from backend.schemas.domain import (
        BusinessVariablesInput, LineProfilesInput, LineAutoReplyInput, QuickReplyInput,
        SettingsUpdateInput, FirstContactAutoresponderAccountsInput, BulkSmsSendInput,
        BulkSmsOptOutInput,
        WorkingHoursInput, MobileMessageConfigInput, FirstContactAutoresponderInput,
        AvailabilityConfigInput, AvailabilitySlotDay, UserAppSettingsInput,
        AiPhotoUpdateInput, DailyAgentNoteInput, LandingContentInput,
    )
    from backend.services.bulk_sms_service import (
        cancel_bulk_sms_campaign,
        create_bulk_sms_campaign,
        get_bulk_sms_campaign_detail,
        list_bulk_sms_campaigns,
        list_bulk_sms_opt_outs,
        pause_bulk_sms_campaign,
        record_bulk_sms_opt_out,
        remove_bulk_sms_opt_out,
        resume_bulk_sms_campaign,
        retry_failed_bulk_sms_campaign,
    )
    from backend.services.settings_service import (
        load_business_variables,
        get_business_variable_values,
        load_quick_replies,
        save_quick_replies,
        load_message_ui_settings,
        load_first_contact_autoresponders,
        save_first_contact_autoresponders,
        render_message_export_csv,
        extract_filtered_bulk_recipients,
        load_public_webpage_enabled,
        save_public_webpage_enabled,
        load_daily_agent_note,
        save_daily_agent_note,
    )
    from backend.services.booking_service import (
        DEFAULT_MAX_DAYS_AHEAD,
        DEFAULT_MIN_BOOKING_NOTICE_MINUTES,
        get_max_booking_days_ahead,
        load_working_hours,
        normalize_max_days_ahead,
        normalize_min_booking_notice_minutes,
    )
    from backend.services.user_service import (
        load_user_app_config,
        public_user_settings_view,
        save_user_app_config,
        publish_user_event,
    )
    from backend.services.ai_photo_service import (
        MAX_AI_PHOTO_BYTES,
        delete_ai_photo,
        detect_ai_photo_image,
        get_ai_photo_file_path,
        get_ai_photo_meta,
        load_ai_photos,
        save_ai_photo,
        update_ai_photo,
    )
    from backend.services.media_asset_service import (
        ImageTooLargeError,
        MAX_IMAGE_ASSET_BYTES,
        MAX_VIDEO_ASSET_BYTES,
        MediaTooLargeError,
        MediaValidationError,
        SUPPORTED_IMAGE_EXTENSIONS,
        UnsupportedImageError,
        delete_landing_media_asset,
        delete_parking_image as delete_parking_image_asset,
        detect_image_asset,
        get_landing_media_slot,
        get_parking_image_state,
        list_landing_media_items,
        load_image_asset_meta,
        resolve_landing_media_file,
        save_landing_media_asset,
        save_parking_image as save_parking_image_asset,
        write_bytes_atomic,
        write_json_atomic,
    )
    from backend.services.landing_content_service import (
        load_landing_content_state,
        reset_landing_content,
        save_landing_content,
    )
except ImportError:
    from core.config import (
        BUSINESS_VARIABLES_PATH, LINE_PROFILES_PATH,
        FIRST_CONTACT_AUTORESPONDER_PATH, WORKING_HOURS_PATH, AVAILABILITY_CONFIG_PATH,
        FIRST_CONTACT_ACCOUNT_KEYS, BASE_DIR, DATA_DIR,
        PROMPTS_DIR, MESSAGE_UI_SETTINGS_PATH, DOTENV_AVAILABLE,
        AUTO_REPLY_GLOBAL_ENABLED, AUTH_PASSWORD, AUTH_USERNAME,
    )
    from core.constants import QUICK_REPLY_DEFAULT_LABELS
    from core.database import get_db
    from core.state import _quick_replies_lock, OUTBOUND_SMS_SEND_LOCK, TRAINING_MODE_ENABLED
    from core.clients import (
        load_line_profiles, save_line_profiles, get_line_profile,
        canonical_phone_number, mobilemessage_service, OPENAI_AVAILABLE,
        OpenAI, openai_client,
    )
    from core.utils import format_dt
    from curator.sanitizer import RESERVED_TEMPLATE_VARIABLES
    from models.domain import BlockedContact, Thread, Message, ThreadEvent
    from schemas.domain import (
        BusinessVariablesInput, LineProfilesInput, LineAutoReplyInput, QuickReplyInput,
        SettingsUpdateInput, FirstContactAutoresponderAccountsInput, BulkSmsSendInput,
        BulkSmsOptOutInput,
        WorkingHoursInput, MobileMessageConfigInput, FirstContactAutoresponderInput,
        AvailabilityConfigInput, AvailabilitySlotDay, UserAppSettingsInput,
        AiPhotoUpdateInput, DailyAgentNoteInput, LandingContentInput,
    )
    from services.bulk_sms_service import (
        cancel_bulk_sms_campaign,
        create_bulk_sms_campaign,
        get_bulk_sms_campaign_detail,
        list_bulk_sms_campaigns,
        list_bulk_sms_opt_outs,
        pause_bulk_sms_campaign,
        record_bulk_sms_opt_out,
        remove_bulk_sms_opt_out,
        resume_bulk_sms_campaign,
        retry_failed_bulk_sms_campaign,
    )
    from services.settings_service import (
        load_business_variables,
        get_business_variable_values,
        load_quick_replies,
        save_quick_replies,
        load_message_ui_settings,
        load_first_contact_autoresponders,
        save_first_contact_autoresponders,
        render_message_export_csv,
        extract_filtered_bulk_recipients,
        load_public_webpage_enabled,
        save_public_webpage_enabled,
        load_daily_agent_note,
        save_daily_agent_note,
    )
    from services.booking_service import (
        DEFAULT_MAX_DAYS_AHEAD,
        DEFAULT_MIN_BOOKING_NOTICE_MINUTES,
        get_max_booking_days_ahead,
        load_working_hours,
        normalize_max_days_ahead,
        normalize_min_booking_notice_minutes,
    )
    from services.user_service import (
        load_user_app_config,
        public_user_settings_view,
        save_user_app_config,
        publish_user_event,
    )
    from services.ai_photo_service import (
        MAX_AI_PHOTO_BYTES,
        delete_ai_photo,
        detect_ai_photo_image,
        get_ai_photo_file_path,
        get_ai_photo_meta,
        load_ai_photos,
        save_ai_photo,
        update_ai_photo,
    )
    from services.media_asset_service import (
        ImageTooLargeError,
        MAX_IMAGE_ASSET_BYTES,
        MAX_VIDEO_ASSET_BYTES,
        MediaTooLargeError,
        MediaValidationError,
        SUPPORTED_IMAGE_EXTENSIONS,
        UnsupportedImageError,
        delete_landing_media_asset,
        delete_parking_image as delete_parking_image_asset,
        detect_image_asset,
        get_landing_media_slot,
        get_parking_image_state,
        list_landing_media_items,
        load_image_asset_meta,
        resolve_landing_media_file,
        save_landing_media_asset,
        save_parking_image as save_parking_image_asset,
        write_bytes_atomic,
        write_json_atomic,
    )
    from services.landing_content_service import (
        load_landing_content_state,
        reset_landing_content,
        save_landing_content,
    )

import sys


def _dyn(name: str, fallback: Any = None) -> Any:
    for mod_name in ("backend.main", "main"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, name):
            return getattr(mod, name)
    return fallback


def _set_dyn(name: str, value: Any) -> None:
    for mod_name in ("backend.main", "main"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, name):
            setattr(mod, name, value)


router = APIRouter()

MAX_PROVIDER_AVATAR_BYTES = MAX_IMAGE_ASSET_BYTES
_PROVIDER_AVATAR_EXTENSIONS = SUPPORTED_IMAGE_EXTENSIONS


def _provider_avatar_paths() -> tuple[str, str]:
    data_dir = _dyn("DATA_DIR", DATA_DIR)
    static_dir = os.path.join(data_dir, "static")
    meta_path = os.path.join(data_dir, "provider_avatar.json")
    return static_dir, meta_path


def _load_provider_avatar_meta() -> Optional[Dict[str, Any]]:
    _, meta_path = _provider_avatar_paths()
    return load_image_asset_meta(meta_path)


def _provider_avatar_state() -> tuple[bool, str, Optional[str], Optional[str]]:
    static_dir, _ = _provider_avatar_paths()
    meta = _load_provider_avatar_meta()
    if meta:
        filename = str(meta.get("filename") or "")
        if re.fullmatch(r"provider_avatar\.(jpg|png|webp)", filename):
            file_path = os.path.join(static_dir, filename)
            if os.path.isfile(file_path):
                updated_at = str(meta.get("updatedAt") or "").strip()
                media_type = str(meta.get("mediaType") or "").strip() or None
                url = (
                    f"/api/public/provider-avatar?v={updated_at}"
                    if updated_at
                    else "/api/public/provider-avatar"
                )
                return True, url, file_path, media_type
    return False, "/api/public/provider-avatar", None, None

@router.get("/api/settings/blocked-contacts")
def list_blocked_contacts(db: Session = Depends(get_db)):
    contacts = db.query(BlockedContact).order_by(
        BlockedContact.blocked_at.desc(), BlockedContact.id.desc()
    ).all()
    return [{
        "id": contact.id,
        "smsAccountKey": contact.sms_account_key,
        "customerPhone": contact.customer_phone,
        "blockedAt": format_dt(contact.blocked_at),
    } for contact in contacts]


@router.delete("/api/settings/blocked-contacts")
def unblock_contact(
    smsAccountKey: Literal["primary", "secondary"] = Query(...),
    customerPhone: str = Query(...),
    db: Session = Depends(get_db),
):
    canonical_phone = canonical_phone_number(customerPhone)
    contact = db.query(BlockedContact).filter(
        BlockedContact.sms_account_key == smsAccountKey,
        BlockedContact.customer_phone == canonical_phone,
    ).first()
    if not contact:
        raise HTTPException(status_code=404, detail="Blocked contact not found")
    db.delete(contact)
    db.commit()
    return {"status": "success", "blocked": False}


@router.post("/api/settings/bulk-sms")
def send_bulk_sms(payload: BulkSmsSendInput, db: Session = Depends(get_db)):
    """Create and enqueue a persistent, rate-limited, window-aware bulk SMS campaign."""
    return create_bulk_sms_campaign(db, payload)


@router.get("/api/settings/bulk-sms/campaigns")
def get_bulk_sms_campaigns(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    return list_bulk_sms_campaigns(db, limit=limit, offset=offset)


@router.get("/api/settings/bulk-sms/campaigns/{campaign_id}")
def get_bulk_sms_campaign(
    campaign_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    status: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    return get_bulk_sms_campaign_detail(
        db, campaign_id, limit=limit, offset=offset, status_filter=status
    )


@router.post("/api/settings/bulk-sms/campaigns/{campaign_id}/pause")
def pause_bulk_sms_campaign_route(campaign_id: str, db: Session = Depends(get_db)):
    return pause_bulk_sms_campaign(db, campaign_id)


@router.post("/api/settings/bulk-sms/campaigns/{campaign_id}/resume")
def resume_bulk_sms_campaign_route(campaign_id: str, db: Session = Depends(get_db)):
    return resume_bulk_sms_campaign(db, campaign_id)


@router.post("/api/settings/bulk-sms/campaigns/{campaign_id}/cancel")
def cancel_bulk_sms_campaign_route(campaign_id: str, db: Session = Depends(get_db)):
    return cancel_bulk_sms_campaign(db, campaign_id)


@router.post("/api/settings/bulk-sms/campaigns/{campaign_id}/retry-failed")
def retry_failed_bulk_sms_campaign_route(campaign_id: str, db: Session = Depends(get_db)):
    return retry_failed_bulk_sms_campaign(db, campaign_id)


@router.get("/api/settings/bulk-sms/audience-preview")
def preview_bulk_sms_audience(
    startDate: Optional[str] = Query(default=None),
    endDate: Optional[str] = Query(default=None),
    includeKeywords: Optional[str] = Query(default=None),
    excludeKeywords: Optional[str] = Query(default=None),
    sortOrder: Literal["asc", "desc"] = Query(default="desc"),
    smsAccountKey: Literal["primary", "secondary"] = Query(default="primary"),
    db: Session = Depends(get_db),
):
    try:
        return extract_filtered_bulk_recipients(
            db,
            start_date=startDate,
            end_date=endDate,
            include_keywords=includeKeywords,
            exclude_keywords=excludeKeywords,
            sort_order=sortOrder,
            sms_account_key=smsAccountKey,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Bulk SMS audience preview failed")
        raise HTTPException(
            status_code=500, detail="Bulk SMS audience preview could not be generated."
        ) from exc


@router.get("/api/settings/bulk-sms/opt-outs")
def get_bulk_sms_opt_outs(
    smsAccountKey: Optional[Literal["primary", "secondary"]] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    return list_bulk_sms_opt_outs(
        db, sms_account_key=smsAccountKey, limit=limit, offset=offset
    )


@router.post("/api/settings/bulk-sms/opt-outs")
def add_bulk_sms_opt_out(payload: BulkSmsOptOutInput, db: Session = Depends(get_db)):
    mm = _dyn("mobilemessage_service", mobilemessage_service)
    normalized = mm.normalize_sms_destination(payload.phone)
    if not normalized:
        raise HTTPException(status_code=422, detail="Invalid Australian mobile number.")
    canonical_phone = canonical_phone_number(normalized)
    row = record_bulk_sms_opt_out(
        db,
        payload.smsAccountKey,
        canonical_phone,
        source="manual_admin",
        trigger_text=payload.reason,
    )
    db.commit()
    db.refresh(row)
    return {
        "id": row.id,
        "smsAccountKey": row.sms_account_key,
        "customerPhone": row.customer_phone,
        "source": row.source,
        "triggerText": row.trigger_text,
        "optedOutAt": format_dt(row.opted_out_at),
    }


@router.delete("/api/settings/bulk-sms/opt-outs")
def delete_bulk_sms_opt_out(
    smsAccountKey: Literal["primary", "secondary"] = Query(default="primary"),
    phone: Optional[str] = Query(default=None),
    customerPhone: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    raw_phone = (phone or customerPhone or "").strip()
    if not raw_phone:
        raise HTTPException(status_code=422, detail="Phone number is required.")
    canonical_phone = canonical_phone_number(raw_phone)
    if not remove_bulk_sms_opt_out(db, smsAccountKey, canonical_phone):
        raise HTTPException(status_code=404, detail="Bulk SMS opt-out not found.")
    db.commit()
    return {"status": "success", "optedOut": False}


@router.get("/api/settings/business-variables")
def get_business_variables():
    return {"variables": load_business_variables()}


@router.post("/api/settings/business-variables")
def save_business_variables(payload: BusinessVariablesInput):
    normalized = []
    seen = set()
    for item in payload.variables:
        key = item.key.strip().lower()
        if not re.fullmatch(r"[a-z][a-z0-9_]*", key):
            raise HTTPException(
                status_code=422,
                detail=f'Variable "{item.key}" must start with a letter and use only lowercase letters, numbers, and underscores.',
            )
        if key in RESERVED_TEMPLATE_VARIABLES:
            raise HTTPException(status_code=422, detail=f'Variable "{key}" is reserved by the application.')
        if key in seen:
            raise HTTPException(status_code=422, detail=f'Variable "{key}" is duplicated.')
        seen.add(key)
        entry = {
            "key": key,
            "label": item.label.strip(),
            "value": item.value.strip(),
        }
        if item.description is not None:
            entry["description"] = item.description.strip()
        if item.required is not None:
            entry["required"] = bool(item.required)
        normalized.append(entry)
    bv_path = _dyn("BUSINESS_VARIABLES_PATH", BUSINESS_VARIABLES_PATH)
    try:
        os.makedirs(os.path.dirname(bv_path), exist_ok=True)
        with open(bv_path, "w", encoding="utf-8") as handle:
            json.dump(normalized, handle, indent=2, ensure_ascii=False)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to save business variables: {exc}")
    return {"status": "success", "variables": load_business_variables()}


@router.get("/api/settings/line-profiles")
def get_line_profiles():
    return {"profiles": load_line_profiles()}


@router.post("/api/settings/line-profiles")
def update_line_profiles(payload: LineProfilesInput):
    profiles = {
        key: _normalize_line_profile(key, getattr(payload, key).model_dump())
        for key in FIRST_CONTACT_ACCOUNT_KEYS
    }
    for key, profile in profiles.items():
        url = profile["informationUrl"]
        if url and not re.match(r"^https?://", url, flags=re.IGNORECASE):
            raise HTTPException(status_code=422, detail=f"{key} information URL must start with http:// or https://")
    try:
        save_line_profiles(profiles)
    except OSError as exc:
        raise HTTPException(status_code=500, detail="Failed to save line profiles.") from exc
    return {"status": "success", "profiles": profiles}


@router.post("/api/settings/line-profiles/{account_key}/auto-reply")
def update_line_auto_reply(
    account_key: Literal["primary", "secondary"],
    payload: LineAutoReplyInput,
):
    """Persist one line's responder switch without overwriting its other settings."""
    profiles = load_line_profiles()
    profiles[account_key]["autoReplyEnabled"] = payload.enabled
    try:
        save_line_profiles(profiles)
    except OSError as exc:
        raise HTTPException(status_code=500, detail="Failed to save the line auto-reply setting.") from exc
    return {
        "status": "success",
        "accountKey": account_key,
        "autoReplyEnabled": payload.enabled,
    }


@router.get("/api/settings/quick-replies/{account_key}")
def get_quick_replies(account_key: Literal["primary", "secondary"]):
    return {
        "accountKey": account_key,
        "replies": load_quick_replies()[account_key],
    }


@router.put("/api/settings/quick-replies/{account_key}/{slot_index}")
def update_quick_reply(
    account_key: Literal["primary", "secondary"],
    slot_index: int,
    payload: QuickReplyInput,
):
    if slot_index < 0 or slot_index >= len(QUICK_REPLY_DEFAULT_LABELS):
        raise HTTPException(status_code=404, detail="Quick-reply button not found.")
    label = payload.label.strip()
    if not label:
        raise HTTPException(status_code=422, detail="Enter a button label.")
    with _quick_replies_lock:
        replies = load_quick_replies()
        replies[account_key][slot_index] = {
            "label": label,
            "content": payload.content,
        }
        try:
            save_quick_replies(replies)
        except OSError as exc:
            raise HTTPException(status_code=500, detail="Failed to save the quick-reply button.") from exc
    return {
        "status": "success",
        "accountKey": account_key,
        "replies": replies[account_key],
    }


@router.get("/api/settings")
def get_settings():
    api_key = os.getenv("OPENAI_API_KEY") or ""
    if api_key:
        if len(api_key) > 12:
            obfuscated_api_key = f"{api_key[:8]}...{api_key[-4:]}"
        else:
            obfuscated_api_key = f"{api_key[:3]}"
    else:
        obfuscated_api_key = ""
        
    prompts_dir = _dyn("PROMPTS_DIR", PROMPTS_DIR)
    base_dir = _dyn("BASE_DIR", BASE_DIR)
    system_prompt_path = os.path.join(prompts_dir, "system_prompt.txt")
    system_prompt_content = "You are a helpful, friendly customer service agent. Use the context and slots."
    if os.path.exists(system_prompt_path):
        try:
            with open(system_prompt_path, "r", encoding="utf-8") as f:
                system_prompt_content = f.read()
        except Exception:
            pass
            
    user_prompt_path = os.path.join(prompts_dir, "user_prompt.txt")
    user_prompt_content = "Customer message: {message}\nKnowledge context:\n{knowledge}\nCalendar openings:\n{slots}"
    if os.path.exists(user_prompt_path):
        try:
            with open(user_prompt_path, "r", encoding="utf-8") as f:
                user_prompt_content = f.read()
        except Exception:
            pass
            
    has_google_credentials = (
        bool(os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")) or
        os.path.exists(os.path.join(base_dir, "service_account.json")) or
        os.path.exists(os.path.join(base_dir, "credentials.json"))
    )
    
    has_custom_provider_avatar, provider_avatar_url, _, _ = _provider_avatar_state()
    message_ui_settings = load_message_ui_settings()

    return {
        "openaiApiKey": obfuscated_api_key,
        "systemPrompt": system_prompt_content,
        "userPrompt": user_prompt_content,
        "hasGoogleCredentials": has_google_credentials,
        "autoReplyGlobalEnabled": _dyn("AUTO_REPLY_GLOBAL_ENABLED", AUTO_REPLY_GLOBAL_ENABLED),
        "trainingModeEnabled": _dyn("TRAINING_MODE_ENABLED", TRAINING_MODE_ENABLED),
        "showMessageAvatars": message_ui_settings["showMessageAvatars"],
        "catchUpLookbackDays": message_ui_settings["catchUpLookbackDays"],
        "routineCodeDeploymentPreAuthorised": message_ui_settings["routineCodeDeploymentPreAuthorised"],
        "publicWebpageEnabled": _dyn("load_public_webpage_enabled", load_public_webpage_enabled)(),
        "providerAvatarUrl": provider_avatar_url,
        "hasCustomProviderAvatar": has_custom_provider_avatar,
    }


@router.post("/api/settings")
def update_settings(payload: SettingsUpdateInput):
    prompts_dir = _dyn("PROMPTS_DIR", PROMPTS_DIR)
    data_dir = _dyn("DATA_DIR", DATA_DIR)
    if payload.systemPrompt is not None:
        system_prompt_path = os.path.join(prompts_dir, "system_prompt.txt")
        os.makedirs(os.path.dirname(system_prompt_path), exist_ok=True)
        with open(system_prompt_path, "w", encoding="utf-8") as f:
            f.write(payload.systemPrompt)

    if payload.userPrompt is not None:
        user_prompt_path = os.path.join(prompts_dir, "user_prompt.txt")
        os.makedirs(os.path.dirname(user_prompt_path), exist_ok=True)
        with open(user_prompt_path, "w", encoding="utf-8") as f:
            f.write(payload.userPrompt)

    if payload.autoReplyGlobalEnabled is not None:
        global AUTO_REPLY_GLOBAL_ENABLED
        AUTO_REPLY_GLOBAL_ENABLED = payload.autoReplyGlobalEnabled
        _set_dyn("AUTO_REPLY_GLOBAL_ENABLED", payload.autoReplyGlobalEnabled)
        auto_reply_path = os.path.join(data_dir, "auto_reply_global.json")
        try:
            os.makedirs(os.path.dirname(auto_reply_path), exist_ok=True)
            with open(auto_reply_path, "w", encoding="utf-8") as f:
                json.dump({"enabled": payload.autoReplyGlobalEnabled}, f, indent=2)
        except Exception as e:
            print(f"Failed to save global auto reply state: {e}")

    if payload.trainingModeEnabled is not None:
        global TRAINING_MODE_ENABLED
        TRAINING_MODE_ENABLED = payload.trainingModeEnabled
        _set_dyn("TRAINING_MODE_ENABLED", payload.trainingModeEnabled)
        training_mode_path = os.path.join(data_dir, "training_mode.json")
        try:
            os.makedirs(os.path.dirname(training_mode_path), exist_ok=True)
            with open(training_mode_path, "w", encoding="utf-8") as f:
                json.dump({"enabled": payload.trainingModeEnabled}, f, indent=2)
        except Exception as e:
            print(f"Failed to save training mode state: {e}")

    if payload.publicWebpageEnabled is not None:
        save_fn = _dyn("save_public_webpage_enabled", save_public_webpage_enabled)
        if callable(save_fn):
            save_fn(payload.publicWebpageEnabled)
        _set_dyn("PUBLIC_WEBPAGE_ENABLED", payload.publicWebpageEnabled)

    if (
        payload.showMessageAvatars is not None
        or payload.catchUpLookbackDays is not None
        or payload.routineCodeDeploymentPreAuthorised is not None
    ):
        ui_path = _dyn("MESSAGE_UI_SETTINGS_PATH", MESSAGE_UI_SETTINGS_PATH)
        try:
            os.makedirs(os.path.dirname(ui_path), exist_ok=True)
            message_ui_settings = load_message_ui_settings()
            if payload.showMessageAvatars is not None:
                message_ui_settings["showMessageAvatars"] = payload.showMessageAvatars
            if payload.catchUpLookbackDays is not None:
                message_ui_settings["catchUpLookbackDays"] = payload.catchUpLookbackDays
            if payload.routineCodeDeploymentPreAuthorised is not None:
                message_ui_settings["routineCodeDeploymentPreAuthorised"] = payload.routineCodeDeploymentPreAuthorised
            with open(ui_path, "w", encoding="utf-8") as handle:
                json.dump(message_ui_settings, handle, indent=2)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Failed to save message UI settings: {exc}")

    if payload.openaiApiKey and "..." not in payload.openaiApiKey:
        env_path = os.path.join(BASE_DIR, ".env")
        lines = []
        if os.path.exists(env_path):
            with open(env_path, "r", encoding="utf-8") as f:
                lines = f.readlines()

        key_found = False
        for i, line in enumerate(lines):
            if line.strip().startswith("OPENAI_API_KEY="):
                lines[i] = f"OPENAI_API_KEY={payload.openaiApiKey}\n"
                key_found = True
                break
        if not key_found:
            lines.append(f"OPENAI_API_KEY={payload.openaiApiKey}\n")

        with open(env_path, "w", encoding="utf-8") as f:
            f.writelines(lines)

        if DOTENV_AVAILABLE:
            load_dotenv(override=True)

        global openai_client
        if OPENAI_AVAILABLE and os.getenv("OPENAI_API_KEY"):
            try:
                openai_client = OpenAI()
                print("OpenAI client re-initialized.")
            except Exception as e:
                print(f"OpenAI client re-initialization failed: {e}")

    return {"status": "success"}


@router.get("/api/settings/first-contact-autoresponder")
def get_first_contact_autoresponder():
    accounts = load_first_contact_autoresponders()
    return {
        **accounts["primary"],
        "accounts": accounts,
        "labels": {"primary": "SMS"},
    }


@router.post("/api/settings/first-contact-autoresponder")
def save_first_contact_autoresponder(
    payload: FirstContactAutoresponderAccountsInput | FirstContactAutoresponderInput,
):
    accounts = load_first_contact_autoresponders()
    if isinstance(payload, FirstContactAutoresponderAccountsInput):
        for key, config in payload.accounts.items():
            accounts[key] = config.model_dump()
    else:
        accounts["primary"] = payload.model_dump()
    try:
        save_first_contact_autoresponders(accounts)
        return {"status": "success", "accounts": load_first_contact_autoresponders()}
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to save first-contact auto-responder settings: {e}",
        )


@router.get("/api/settings/messages/export.csv")
def export_messages_csv(
    startDate: Optional[str] = Query(default=None),
    endDate: Optional[str] = Query(default=None),
    includeKeywords: Optional[str] = Query(default=None),
    excludeKeywords: Optional[str] = Query(default=None),
    sortOrder: Literal["asc", "desc"] = Query(default="asc"),
    db: Session = Depends(get_db),
):
    try:
        content = render_message_export_csv(
            db,
            start_date=startDate,
            end_date=endDate,
            include_keywords=includeKeywords,
            exclude_keywords=excludeKeywords,
            sort_order=sortOrder,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Message CSV export failed")
        raise HTTPException(status_code=500, detail="Message export could not be generated.") from exc

    filename = f"messages-export-{datetime.now(timezone.utc):%Y%m%d}.csv"
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/api/settings/webpage")
def get_webpage_setting():
    load_fn = _dyn("load_public_webpage_enabled", load_public_webpage_enabled)
    return {"publicWebpageEnabled": load_fn() if callable(load_fn) else True}


@router.post("/api/settings/webpage")
def update_webpage_setting(payload: Dict[str, Any]):
    enabled = payload.get("publicWebpageEnabled")
    if enabled is None:
        enabled = payload.get("enabled")
    if enabled is None:
        raise HTTPException(status_code=422, detail="Missing 'publicWebpageEnabled' or 'enabled' boolean.")
    enabled_bool = bool(enabled)
    save_fn = _dyn("save_public_webpage_enabled", save_public_webpage_enabled)
    if callable(save_fn):
        save_fn(enabled_bool)
    _set_dyn("PUBLIC_WEBPAGE_ENABLED", enabled_bool)
    return {"status": "success", "publicWebpageEnabled": enabled_bool}


@router.get("/api/settings/availability")
def get_availability_settings():
    avail_path = AVAILABILITY_CONFIG_PATH
    if os.path.exists(avail_path):
        try:
            with open(avail_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and "weeklyHours" in data:
                    return {
                        "maxDaysAhead": (
                            normalize_max_days_ahead(data["maxDaysAhead"])
                            if "maxDaysAhead" in data
                            else DEFAULT_MAX_DAYS_AHEAD
                        ),
                        "minBookingNoticeMinutes": normalize_min_booking_notice_minutes(
                            data.get("minBookingNoticeMinutes")
                        ),
                        "weeklyHours": data["weeklyHours"],
                    }
        except Exception as exc:
            logger.warning("Could not read availability config: %s", exc)

    # If missing, initialize from working_hours.json by expanding open..close into 30-minute slots
    wh = load_working_hours()
    weekly_hours = []
    for entry in wh:
        day = entry.get("day", "")
        enabled = entry.get("enabled", True)
        open_time = entry.get("open", "09:00")
        close_time = entry.get("close", "17:00")
        slots = []
        if enabled and open_time and close_time:
            try:
                oh, om = map(int, open_time.split(":"))
                ch, cm = map(int, close_time.split(":"))
                curr = oh * 60 + om
                end = ch * 60 + cm
                while curr + 30 <= end:
                    slots.append(f"{curr // 60:02d}:{curr % 60:02d}")
                    curr += 30
            except Exception:
                slots = []
        weekly_hours.append({
            "day": day,
            "enabled": enabled,
            "open": open_time,
            "close": close_time,
            "slots": slots,
        })

    config = {
        "maxDaysAhead": DEFAULT_MAX_DAYS_AHEAD,
        "minBookingNoticeMinutes": DEFAULT_MIN_BOOKING_NOTICE_MINUTES,
        "weeklyHours": weekly_hours,
    }
    try:
        os.makedirs(os.path.dirname(avail_path), exist_ok=True)
        with open(avail_path, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)
    except Exception as exc:
        logger.warning("Could not initialize availability config: %s", exc)

    return config


@router.post("/api/settings/availability")
def save_availability_settings(payload: AvailabilityConfigInput):
    avail_path = AVAILABILITY_CONFIG_PATH
    try:
        os.makedirs(os.path.dirname(avail_path), exist_ok=True)
        if payload.minBookingNoticeMinutes is not None:
            min_notice_minutes = normalize_min_booking_notice_minutes(payload.minBookingNoticeMinutes)
        else:
            min_notice_minutes = DEFAULT_MIN_BOOKING_NOTICE_MINUTES
            if os.path.exists(avail_path):
                try:
                    with open(avail_path, "r", encoding="utf-8") as f:
                        existing_cfg = json.load(f)
                        if isinstance(existing_cfg, dict):
                            min_notice_minutes = normalize_min_booking_notice_minutes(
                                existing_cfg.get("minBookingNoticeMinutes")
                            )
                except Exception as exc:
                    logger.warning("Could not read existing availability config: %s", exc)

        config_data = {
            "maxDaysAhead": payload.maxDaysAhead,
            "minBookingNoticeMinutes": min_notice_minutes,
            "weeklyHours": [day.model_dump() for day in payload.weeklyHours],
        }
        with open(avail_path, "w", encoding="utf-8") as f:
            json.dump(config_data, f, indent=2)

        # Update working_hours.json for backwards compatibility
        wh_entries = []
        for day_cfg in payload.weeklyHours:
            if day_cfg.enabled and day_cfg.slots:
                sorted_slots = sorted(day_cfg.slots, key=lambda s: tuple(map(int, s.split(":"))))
                open_str = sorted_slots[0]
                last_slot = sorted_slots[-1]
                lh, lm = map(int, last_slot.split(":"))
                close_m = lh * 60 + lm + 30
                close_str = f"{close_m // 60:02d}:{close_m % 60:02d}"
            else:
                open_str = day_cfg.open or "09:00"
                close_str = day_cfg.close or "17:00"
            wh_entries.append({
                "day": day_cfg.day,
                "enabled": day_cfg.enabled,
                "open": open_str,
                "close": close_str,
            })

        os.makedirs(os.path.dirname(WORKING_HOURS_PATH), exist_ok=True)
        with open(WORKING_HOURS_PATH, "w", encoding="utf-8") as f:
            json.dump(wh_entries, f, indent=2)

        return {
            "status": "success",
            "maxDaysAhead": payload.maxDaysAhead,
            "minBookingNoticeMinutes": min_notice_minutes,
            "weeklyHours": [day.model_dump() for day in payload.weeklyHours],
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to save availability settings: {e}")

@router.get("/api/settings/working-hours")
def get_working_hours():
    return load_working_hours()


@router.post("/api/settings/working-hours")
def save_working_hours(payload: WorkingHoursInput):
    try:
        os.makedirs(os.path.dirname(WORKING_HOURS_PATH), exist_ok=True)
        data = [entry.model_dump() for entry in payload.hours]
        with open(WORKING_HOURS_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

        # Synchronize availability_config.json if it exists (or create it),
        # updating each day's open, close, enabled, and expanding open..close
        # into 30-minute interval slots for that day, preserving maxDaysAhead
        # and minBookingNoticeMinutes.
        max_days_ahead = DEFAULT_MAX_DAYS_AHEAD
        min_notice_minutes = DEFAULT_MIN_BOOKING_NOTICE_MINUTES
        avail_path = AVAILABILITY_CONFIG_PATH
        if os.path.exists(avail_path):
            try:
                with open(avail_path, "r", encoding="utf-8") as f:
                    existing_cfg = json.load(f)
                    if isinstance(existing_cfg, dict):
                        max_days_ahead = (
                            normalize_max_days_ahead(existing_cfg["maxDaysAhead"])
                            if "maxDaysAhead" in existing_cfg
                            else DEFAULT_MAX_DAYS_AHEAD
                        )
                        min_notice_minutes = normalize_min_booking_notice_minutes(
                            existing_cfg.get("minBookingNoticeMinutes")
                        )
            except Exception as exc:
                logger.warning("Could not read existing availability config: %s", exc)

        weekly_hours = []
        for entry in data:
            day = entry.get("day", "")
            enabled = bool(entry.get("enabled", True))
            open_time = entry.get("open", "09:00")
            close_time = entry.get("close", "17:00")
            slots = []
            if enabled and open_time and close_time:
                try:
                    oh, om = map(int, open_time.split(":"))
                    ch, cm = map(int, close_time.split(":"))
                    curr = oh * 60 + om
                    end = ch * 60 + cm
                    while curr + 30 <= end:
                        slots.append(f"{curr // 60:02d}:{curr % 60:02d}")
                        curr += 30
                except Exception:
                    slots = []
            weekly_hours.append({
                "day": day,
                "enabled": enabled,
                "open": open_time,
                "close": close_time,
                "slots": slots,
            })

        avail_config = {
            "maxDaysAhead": max_days_ahead,
            "minBookingNoticeMinutes": min_notice_minutes,
            "weeklyHours": weekly_hours,
        }
        os.makedirs(os.path.dirname(avail_path), exist_ok=True)
        with open(avail_path, "w", encoding="utf-8") as f:
            json.dump(avail_config, f, indent=2)

        return {"status": "success"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to save working hours: {e}")


@router.get("/api/settings/mobilemessage")
def get_mobilemessage_settings():
    ms = _dyn("mobilemessage_service", mobilemessage_service)
    config = ms.load_config()
    mm_enabled = config.get("mobilemessageEnabled")
    if mm_enabled is None:
        mm_enabled = config.get("enabled", False)
    return {
        "outboundProvider": config.get("outboundProvider", "android_gateway"),
        "androidGatewayEnabled": bool(config.get("androidGatewayEnabled", True)),
        "androidGatewayUrl": config.get("androidGatewayUrl", ""),
        "androidGatewayUsername": config.get("androidGatewayUsername", ""),
        "androidGatewayPassword": "",
        "hasAndroidGatewayPassword": bool(config.get("androidGatewayPassword")),
        "androidGatewaySimNumber": config.get("androidGatewaySimNumber"),
        "androidGatewayWebhookSecret": "",
        "hasAndroidGatewayWebhookSecret": bool(config.get("androidGatewayWebhookSecret")),
        "mobilemessageEnabled": bool(mm_enabled),
        "username": config.get("username", ""),
        "password": "",
        "hasPassword": bool(config.get("password")),
        "sender": config.get("sender", ""),
        "enabled": bool(config.get("enabled", False)),
    }


@router.post("/api/settings/mobilemessage")
def save_mobilemessage_settings(payload: MobileMessageConfigInput):
    ms = _dyn("mobilemessage_service", mobilemessage_service)
    existing = ms.load_config()
    data = payload.model_dump()
    mm_password = str(data.get("password") or "").strip() or str(existing.get("password") or "")
    agw_password = str(data.get("androidGatewayPassword") or "").strip() or str(existing.get("androidGatewayPassword") or "")
    if data.get("clearAndroidGatewayWebhookSecret"):
        agw_secret = ""
    else:
        agw_secret = str(data.get("androidGatewayWebhookSecret") or "").strip() or str(existing.get("androidGatewayWebhookSecret") or "")
    mm_enabled = payload.mobilemessageEnabled if payload.mobilemessageEnabled is not None else payload.enabled
    to_save = {
        "outboundProvider": payload.outboundProvider,
        "androidGatewayEnabled": bool(payload.androidGatewayEnabled),
        "androidGatewayUrl": str(payload.androidGatewayUrl or "").strip(),
        "androidGatewayUsername": str(payload.androidGatewayUsername or "").strip(),
        "androidGatewayPassword": agw_password,
        "androidGatewaySimNumber": payload.androidGatewaySimNumber,
        "androidGatewayWebhookSecret": agw_secret,
        "mobilemessageEnabled": bool(mm_enabled),
        "username": str(payload.username or "").strip(),
        "password": mm_password,
        "sender": str(payload.sender or "").strip(),
        "enabled": bool(mm_enabled and str(payload.username or "").strip() and mm_password),
    }
    success = ms.save_config(to_save)
    if not success:
        raise HTTPException(status_code=500, detail="Failed to save SMS gateway configuration.")
    return {"status": "success"}


@router.post("/api/settings/provider-avatar")
async def upload_provider_avatar(file: UploadFile = File(...)):
    data = await file.read(MAX_PROVIDER_AVATAR_BYTES + 1)
    await file.close()
    if len(data) > MAX_PROVIDER_AVATAR_BYTES:
        raise HTTPException(status_code=413, detail="Avatar image must be no larger than 5 MB.")
    detected = detect_image_asset(data)
    if not detected:
        raise HTTPException(status_code=415, detail="Use a JPEG, PNG, or WebP image.")

    ext, media_type = detected
    static_dir, meta_path = _provider_avatar_paths()
    filename = f"provider_avatar.{ext}"
    dest_path = os.path.join(static_dir, filename)
    previous_meta = _load_provider_avatar_meta()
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
    except OSError as exc:
        if previous_filename != filename and os.path.isfile(dest_path):
            try:
                os.unlink(dest_path)
            except OSError:
                pass
        raise HTTPException(status_code=500, detail="Could not save provider avatar metadata.") from exc

    for old_ext in _PROVIDER_AVATAR_EXTENSIONS:
        if old_ext == ext:
            continue
        old_path = os.path.join(static_dir, f"provider_avatar.{old_ext}")
        if os.path.isfile(old_path):
            try:
                os.unlink(old_path)
            except OSError:
                pass

    return {
        "status": "ok",
        "providerAvatarUrl": f"/api/public/provider-avatar?v={updated_at}",
        "hasCustomProviderAvatar": True,
    }


@router.delete("/api/settings/provider-avatar")
def delete_provider_avatar():
    static_dir, meta_path = _provider_avatar_paths()
    meta = _load_provider_avatar_meta()
    if meta:
        filename = str(meta.get("filename") or "")
        if re.fullmatch(r"provider_avatar\.(jpg|png|webp)", filename):
            target_path = os.path.join(static_dir, filename)
            if os.path.isfile(target_path):
                os.unlink(target_path)
    for ext in _PROVIDER_AVATAR_EXTENSIONS:
        candidate = os.path.join(static_dir, f"provider_avatar.{ext}")
        if os.path.isfile(candidate):
            os.unlink(candidate)
    if os.path.isfile(meta_path):
        os.unlink(meta_path)
    return {
        "status": "ok",
        "providerAvatarUrl": "/api/public/provider-avatar",
        "hasCustomProviderAvatar": False,
    }


@router.api_route("/api/public/provider-avatar", methods=["GET", "HEAD"])
def get_public_provider_avatar():
    has_custom, _, custom_path, media_type = _provider_avatar_state()
    if has_custom and custom_path:
        return FileResponse(custom_path, media_type=media_type)

    base_dir = _dyn("BASE_DIR", BASE_DIR)
    repo_root = os.path.dirname(base_dir)
    for candidate in (
        os.path.join(repo_root, "frontend", "dist", "tori_avatar.jpg"),
        os.path.join(repo_root, "frontend", "public", "tori_avatar.jpg"),
    ):
        if os.path.isfile(candidate):
            return FileResponse(candidate, media_type="image/jpeg")

    raise HTTPException(status_code=404, detail="Provider avatar not found")


@router.get("/api/settings/parking-image")
def get_parking_image():
    state = get_parking_image_state()
    return {
        "parkingImageUrl": state["url"],
        "hasParkingImage": state["hasParkingImage"],
    }


@router.post("/api/settings/parking-image")
async def upload_parking_image(file: UploadFile = File(...)):
    data = await file.read(MAX_IMAGE_ASSET_BYTES + 1)
    await file.close()
    try:
        state = save_parking_image_asset(data)
    except ImageTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except UnsupportedImageError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail="Could not save parking image metadata.") from exc
    return {
        "status": "ok",
        "parkingImageUrl": state["url"],
        "hasParkingImage": True,
    }


@router.delete("/api/settings/parking-image")
def delete_parking_image():
    delete_parking_image_asset()
    return {
        "status": "ok",
        "parkingImageUrl": "",
        "hasParkingImage": False,
    }


@router.api_route("/api/public/parking-image", methods=["GET", "HEAD"])
def get_public_parking_image():
    state = get_parking_image_state()
    file_path = state.get("filePath")
    if state["hasParkingImage"] and file_path:
        return FileResponse(
            file_path,
            media_type=state.get("mediaType"),
            headers={"Cache-Control": "no-store"},
        )
    raise HTTPException(status_code=404, detail="Parking image not found")


@router.get("/api/settings/landing-media")
def get_landing_media():
    return {"items": list_landing_media_items()}


@router.post("/api/settings/landing-media/{slot_id}")
async def upload_landing_media(slot_id: str, file: UploadFile = File(...)):
    try:
        slot = get_landing_media_slot(slot_id)
    except ValueError as exc:
        await file.close()
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    max_bytes = MAX_VIDEO_ASSET_BYTES if slot["kind"] == "video" else MAX_IMAGE_ASSET_BYTES
    try:
        data = await file.read(max_bytes + 1)
    finally:
        await file.close()

    if len(data) > max_bytes:
        limit_mb = 25 if slot["kind"] == "video" else 5
        raise HTTPException(
            status_code=413,
            detail=f"Landing page {slot['kind']} must be no larger than {limit_mb} MB.",
        )

    try:
        item = save_landing_media_asset(slot_id, data, file.filename or "")
    except MediaTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except MediaValidationError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail="Could not save landing media asset.") from exc

    return {"status": "ok", "item": item}


@router.delete("/api/settings/landing-media/{slot_id}")
def delete_landing_media(slot_id: str):
    try:
        item = delete_landing_media_asset(slot_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail="Could not reset landing media asset.") from exc
    return {"status": "ok", "item": item}


@router.api_route("/api/public/landing-media/{slot_id}", methods=["GET", "HEAD"])
def get_public_landing_media(slot_id: str):
    try:
        file_path, media_type, _ = resolve_landing_media_file(slot_id)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail="Landing media not found") from exc
    return FileResponse(
        file_path,
        media_type=media_type,
        headers={"Cache-Control": "no-store"},
    )


@router.get("/api/settings/landing-content")
def get_landing_content():
    try:
        return load_landing_content_state()
    except (RuntimeError, OSError) as exc:
        logger.exception("Failed to load landing content state")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.put("/api/settings/landing-content")
def update_landing_content(payload: LandingContentInput):
    try:
        return save_landing_content(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (RuntimeError, OSError) as exc:
        logger.exception("Failed to save landing content")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.delete("/api/settings/landing-content")
def delete_landing_content():
    try:
        return reset_landing_content()
    except (RuntimeError, OSError) as exc:
        logger.exception("Failed to reset landing content")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/api/settings/user-app")
@router.get("/api/settings/employee-app")
def get_user_app_settings():
    return public_user_settings_view()


@router.post("/api/settings/user-app")
@router.post("/api/settings/employee-app")
def update_user_app_settings(payload: UserAppSettingsInput):
    auth_pw = _dyn("AUTH_PASSWORD", AUTH_PASSWORD)
    auth_user = _dyn("AUTH_USERNAME", AUTH_USERNAME)
    try:
        saved = save_user_app_config(
            payload.model_dump(),
            auth_password=auth_pw,
            auth_username=auth_user,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "success", **public_user_settings_view(saved)}


@router.get("/api/settings/ai-photos")
def list_ai_photos():
    return {"photos": load_ai_photos()}


@router.post("/api/settings/ai-photos")
async def upload_ai_photo(
    file: UploadFile = File(...),
    label: str = Form(""),
):
    data = await file.read(MAX_AI_PHOTO_BYTES + 1)
    await file.close()
    if len(data) > MAX_AI_PHOTO_BYTES:
        raise HTTPException(status_code=413, detail="Photo must be no larger than 1.5 MB.")
    if not detect_ai_photo_image(data):
        raise HTTPException(status_code=415, detail="Use a JPEG, PNG, or WebP image.")
    try:
        photo = save_ai_photo(data, label=label)
    except ValueError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    return {"status": "ok", "photo": photo}


@router.patch("/api/settings/ai-photos/{photo_id}")
def update_ai_photo_endpoint(photo_id: str, payload: AiPhotoUpdateInput):
    try:
        updated = update_ai_photo(
            photo_id,
            label=payload.label,
            ok_to_share=payload.okToShare,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="AI photo not found")
    return {"status": "ok", "photo": updated}


@router.delete("/api/settings/ai-photos/{photo_id}")
def remove_ai_photo(photo_id: str):
    if not delete_ai_photo(photo_id):
        raise HTTPException(status_code=404, detail="AI photo not found")
    return {"status": "ok", "deletedPhotoId": photo_id}


@router.get("/api/settings/daily-note")
def get_daily_agent_note():
    return load_daily_agent_note()


@router.post("/api/settings/daily-note")
def update_daily_agent_note(payload: DailyAgentNoteInput):
    try:
        saved = save_daily_agent_note(payload.note, payload.expiresPreset)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "success", **saved}


@router.get("/api/settings/ai-photos/{photo_id}/file")
def get_ai_photo_file(photo_id: str):
    file_path = get_ai_photo_file_path(photo_id)
    if not file_path:
        raise HTTPException(status_code=404, detail="AI photo not found")
    meta = get_ai_photo_meta(photo_id)
    media_type = str(meta.get("mediaType") or "").strip() if meta else None
    return FileResponse(file_path, media_type=media_type or None)


__all__ = [
    "router",
    "list_blocked_contacts",
    "unblock_contact",
    "send_bulk_sms",
    "get_bulk_sms_campaigns",
    "get_bulk_sms_campaign",
    "pause_bulk_sms_campaign_route",
    "resume_bulk_sms_campaign_route",
    "cancel_bulk_sms_campaign_route",
    "retry_failed_bulk_sms_campaign_route",
    "get_bulk_sms_opt_outs",
    "preview_bulk_sms_audience",
    "add_bulk_sms_opt_out",
    "delete_bulk_sms_opt_out",
    "get_business_variables",
    "save_business_variables",
    "get_line_profiles",
    "update_line_profiles",
    "update_line_auto_reply",
    "get_quick_replies",
    "update_quick_reply",
    "get_settings",
    "update_settings",
    "get_first_contact_autoresponder",
    "save_first_contact_autoresponder",
    "export_messages_csv",
    "get_working_hours",
    "save_working_hours",
    "get_availability_settings",
    "save_availability_settings",
    "get_webpage_setting",
    "update_webpage_setting",
    "get_mobilemessage_settings",
    "save_mobilemessage_settings",
    "get_user_app_settings",
    "update_user_app_settings",
    "upload_provider_avatar",
    "delete_provider_avatar",
    "get_public_provider_avatar",
    "get_parking_image",
    "upload_parking_image",
    "delete_parking_image",
    "get_public_parking_image",
    "get_landing_media",
    "upload_landing_media",
    "delete_landing_media",
    "get_public_landing_media",
    "get_landing_content",
    "update_landing_content",
    "delete_landing_content",
    "list_ai_photos",
    "upload_ai_photo",
    "update_ai_photo_endpoint",
    "remove_ai_photo",
    "get_ai_photo_file",
    "get_daily_agent_note",
    "update_daily_agent_note",
]
