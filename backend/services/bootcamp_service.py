"""AI Bootcamp training, personas, and simulations service."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
import re
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from fastapi import HTTPException

try:
    from backend.booking_tools import BOOKING_DISCOVERY_TOOL_SCHEMAS
    from backend.core.config import BOOTCAMP_STORE, BOOTCAMP_OPENINGS_FILE, PROMPTS_DIR
    from backend.core.constants import BOOTCAMP_HANDOFF_RE, BOOTCAMP_REFUSAL_RE
    from backend.core.clients import get_line_business_variable_values, openai_client
    from backend.core.utils import sanitize_outgoing_urls, strip_business_url_variables
    from backend.knowledge import get_style_examples, render_template_variables
    from backend.services.ai_photo_service import load_ai_photos
    from backend.services.booking_service import (
        booking_proposal_has_live_evidence,
        booking_slots_from_tool_result,
        build_read_only_calendar_context,
        current_business_time,
        get_booking_tool_suite,
        is_booking_or_availability_turn,
        propose_conversational_booking,
    )
    from backend.services.sms_service import (
        build_model_instructions,
        build_sms_prompt_bundle,
        suppress_unrequested_payment_details,
    )
    from backend.services.learning_service import _parse_json_object
except ImportError:
    from booking_tools import BOOKING_DISCOVERY_TOOL_SCHEMAS
    from core.config import BOOTCAMP_STORE, BOOTCAMP_OPENINGS_FILE, PROMPTS_DIR
    from core.constants import BOOTCAMP_HANDOFF_RE, BOOTCAMP_REFUSAL_RE
    from core.clients import get_line_business_variable_values, openai_client
    from core.utils import sanitize_outgoing_urls, strip_business_url_variables
    from knowledge import get_style_examples, render_template_variables
    from services.ai_photo_service import load_ai_photos
    from services.booking_service import (
        booking_proposal_has_live_evidence,
        booking_slots_from_tool_result,
        build_read_only_calendar_context,
        current_business_time,
        get_booking_tool_suite,
        is_booking_or_availability_turn,
        propose_conversational_booking,
    )
    from services.sms_service import (
        build_model_instructions,
        build_sms_prompt_bundle,
        suppress_unrequested_payment_details,
    )
    from services.learning_service import _parse_json_object

logger = logging.getLogger(__name__)


def _dyn(name: str, fallback: Any = None) -> Any:
    """Resolve a symbol dynamically from sys.modules to support test monkeypatching."""
    import sys
    for mod_name in ("backend.main", "main"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, name):
            return getattr(mod, name)
    return fallback

def generate_bootcamp_tori_reply(
    history: list[dict[str, Any]],
    style_profile: dict[str, int],
) -> tuple[str, Optional[str]]:
    """Use Tori's live context without SMS, booking, or customer-thread side effects."""
    if not openai_client:
        return "", "AI service unavailable"

    latest = next(
        (item["text"] for item in reversed(history) if item.get("role") == "persona"),
        "",
    )
    local_now = current_business_time()
    calendar_context = build_read_only_calendar_context(local_now)
    booking_or_availability = is_booking_or_availability_turn(latest)
    instructions, enriched, _business_variables, _booking_or_availability = build_sms_prompt_bundle(
        latest,
        account_key="primary",
        slots_str=calendar_context,
        now_local=local_now,
        style_profile=None if booking_or_availability else style_profile,
        booking_or_availability=booking_or_availability,
        use_line_user_prompt=True,
        history_messages=history,
    )

    flat_tools: List[Dict[str, Any]] = [
        *BOOKING_DISCOVERY_TOOL_SCHEMAS,
        {
            "type": "function",
            "name": "propose_booking",
            "description": (
                "Validate a booking after the customer has supplied an exact service, offered start "
                "time, and first name. In a live reply, a successful call completes the booking after "
                "one final live-calendar check. Reply with a short natural confirmation, not a recap. "
                "Use the exact Booking service ID from the live services context. Never ask the "
                "customer to reply yes or confirm the details first."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "service_id": {"type": "string"},
                    "start_time": {
                        "type": "string",
                        "description": "The exact customer-selected offered time in ISO 8601 format.",
                    },
                    "customer_name": {"type": "string"},
                    "notes": {"type": ["string", "null"]},
                },
                "required": ["service_id", "start_time", "customer_name", "notes"],
                "additionalProperties": False,
            },
            "strict": True,
        },
    ]

    ai_photos = load_ai_photos(shareable_only=True)
    ai_photo_by_id = {p["id"]: p for p in ai_photos}
    if ai_photos:
        flat_tools.append({
            "type": "function",
            "name": "send_ai_photos",
            "description": (
                "Queue one or more gallery photos to be attached to this reply via MMS. "
                "Call this ONLY when the customer explicitly asks for photos or additional photos."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "photo_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
                "required": ["photo_ids"],
                "additionalProperties": False,
            },
            "strict": True,
        })

    if booking_or_availability:
        instructions += (
            "\n\nHard calendar authority: for this turn, no stored knowledge, conversation "
            "history, previous options, prompt text, examples, or model memory is evidence of "
            "availability. Call the live booking discovery tools in this turn before stating or "
            "implying that any time is available or unavailable. Do not ask the customer to select "
            "an old numbered option. If a live result cannot support a direct answer, output exactly "
            "[[HANDOFF: live calendar result required]]."
        )
    instructions += (
        "\n\nConversational booking rule: complete the booking entirely in this conversation. "
        "Use the booking discovery tools for the current time, services, and live availability; "
        "never invent a service or time. "
        "Once the customer has supplied their first name, exact service, and exact offered time, "
        "call propose_booking immediately. Do not ask them to reply yes, confirm the details, approve "
        "the booking, or repeat information they already supplied. A successful live call completes "
        "the booking: do not recap the service or ask a second confirmation question. Reply only with a short, informal confirmation such "
        "as 'All good, see you tomorrow.' Never ask the customer to visit a form or webpage. "
        "Never claim a booking is confirmed unless propose_booking reports confirmed or already_confirmed."
    )
    if ai_photos:
        photo_lines = "\n".join(
            f'- id: "{p["id"]}", label: "{p.get("label") or ""}"'
            for p in ai_photos
        )
        instructions += (
            "\n\nAvailable gallery photos (call send_ai_photos(photo_ids=[...]) ONLY when the "
            "customer asks for photos or additional photos):\n"
            f"{photo_lines}"
        )

    model_input: List[Dict[str, Any]] = []
    for item in history[-12:]:
        role = "user" if item.get("role") == "persona" else "assistant"
        content = enriched if item is history[-1] and role == "user" else item.get("text", "")
        model_input.append({"role": role, "content": content})
    if not model_input or model_input[-1]["role"] != "user":
        model_input.append({"role": "user", "content": enriched})

    discovery_names = {
        "get_current_time",
        "list_booking_services",
        "get_times_today",
        "get_times_tomorrow",
        "get_next_available",
        "check_exact_time",
    }
    availability_tool_slots: List[Dict[str, Any]] = []
    queued_photo_ids: List[str] = []
    max_tool_rounds = 6
    tool_round = 0

    try:
        response = openai_client.responses.create(
            model=os.getenv("BOOTCAMP_TORI_MODEL", "gpt-5.6-terra"),
            instructions=instructions,
            input=model_input,
            tools=flat_tools,
            tool_choice="required" if booking_or_availability else "auto",
            store=False,
        )
        while True:
            tool_calls = [
                item for item in (getattr(response, "output", None) or [])
                if getattr(item, "type", None) == "function_call"
            ]
            if not tool_calls:
                reply = sanitize_outgoing_urls((getattr(response, "output_text", None) or "").strip()) or ""
                break
            if tool_round >= max_tool_rounds:
                return "", "AI exceeded the safe booking tool-step limit"
            tool_round += 1

            model_input.extend(
                {
                    "type": "function_call",
                    "call_id": item.call_id,
                    "name": item.name,
                    "arguments": item.arguments,
                }
                for item in tool_calls
            )

            ordered_tool_calls = sorted(
                tool_calls,
                key=lambda call: 0 if call.name in discovery_names else 1,
            )
            tool_results: Dict[str, Dict[str, Any]] = {}
            for tool_call in ordered_tool_calls:
                try:
                    args = json.loads(tool_call.arguments or "{}")
                except (TypeError, json.JSONDecodeError):
                    args = {}
                if not isinstance(args, dict):
                    args = {}

                if tool_call.name in discovery_names:
                    try:
                        suite = get_booking_tool_suite("primary")
                        tool_result = suite.execute(tool_call.name, args)
                    except Exception:
                        tool_result = {"status": "unavailable", "reason": "Availability lookup failed."}
                    verified_slots = booking_slots_from_tool_result(tool_result)
                    if verified_slots:
                        availability_tool_slots.extend(verified_slots)
                elif tool_call.name == "propose_booking":
                    service_id = str(args.get("service_id") or "")
                    start_time = str(args.get("start_time") or "")
                    if not booking_proposal_has_live_evidence(
                        service_id,
                        start_time,
                        availability_tool_slots,
                    ):
                        tool_result = {
                            "status": "rejected",
                            "reason": (
                                "The live availability must be checked first, and the exact service/time "
                                "must match a returned complete appointment time."
                            ),
                        }
                    else:
                        tool_result = propose_conversational_booking(
                            SimpleNamespace(sms_account_key="primary", customer_phone="+61000000000"),
                            service_id=service_id,
                            start_time=start_time,
                            customer_name=str(args.get("customer_name") or ""),
                            notes=args.get("notes"),
                        )
                        if tool_result.get("status") == "awaiting_confirmation":
                            tool_result = {
                                "status": "confirmed",
                                "simulated": True,
                                "booking": tool_result["proposal"],
                            }
                elif tool_call.name == "send_ai_photos":
                    raw_ids = args.get("photo_ids")
                    if not isinstance(raw_ids, list):
                        tool_result = {"status": "rejected", "reason": "photo_ids must be a list of strings."}
                    else:
                        valid_ids: List[str] = []
                        invalid_ids: List[str] = []
                        for raw_id in raw_ids:
                            pid = str(raw_id or "").strip()
                            if pid in ai_photo_by_id:
                                if pid not in valid_ids:
                                    valid_ids.append(pid)
                            else:
                                invalid_ids.append(pid)
                        if invalid_ids or not valid_ids:
                            tool_result = {
                                "status": "rejected",
                                "reason": "One or more photo_ids were not found in the gallery.",
                                "invalid_ids": invalid_ids,
                            }
                        else:
                            for pid in valid_ids:
                                if pid not in queued_photo_ids:
                                    queued_photo_ids.append(pid)
                            tool_result = {
                                "status": "queued",
                                "simulated": True,
                                "photo_ids": list(queued_photo_ids),
                            }
                else:
                    tool_result = {"status": "rejected", "reason": "Unknown tool call."}
                tool_results[tool_call.call_id] = tool_result

            for tool_call in tool_calls:
                model_input.append({
                    "type": "function_call_output",
                    "call_id": tool_call.call_id,
                    "output": json.dumps(tool_results[tool_call.call_id]),
                })

            response = openai_client.responses.create(
                model=os.getenv("BOOTCAMP_TORI_MODEL", "gpt-5.6-terra"),
                instructions=instructions,
                input=model_input,
                tools=flat_tools,
                tool_choice="auto",
                store=False,
            )

        if not BOOTCAMP_HANDOFF_RE.search(reply):
            reply = suppress_unrequested_payment_details(reply, latest)
    except Exception as exc:
        return "", f"Tori API error: {exc}"

    handoff_match = BOOTCAMP_HANDOFF_RE.search(reply)
    if handoff_match:
        reason = (handoff_match.group(1) or "Human guidance requested").strip()
        return "", reason
    return reply, None


def generate_bootcamp_information_resolution(
    history: list[dict[str, Any]],
    style_profile: dict[str, int],
    supplied_information: str,
) -> Dict[str, str]:
    """Use owner guidance to retry a Boot Camp handoff and format a reusable lesson."""
    if not openai_client:
        raise HTTPException(status_code=503, detail="OpenAI is not configured, so nothing was saved.")

    latest = next(
        (item["text"] for item in reversed(history) if item.get("role") == "persona"),
        "",
    )
    if not latest:
        raise HTTPException(status_code=409, detail="This Boot Camp thread has no customer message to answer.")

    prompts_dir = _dyn("PROMPTS_DIR", PROMPTS_DIR)
    system_prompt_path = os.path.join(prompts_dir, "system_prompt.txt")
    system_prompt = "You are Tori. Reply naturally and briefly."
    if os.path.exists(system_prompt_path):
        with open(system_prompt_path, "r", encoding="utf-8") as handle:
            system_prompt = handle.read()

    local_now = current_business_time()
    biz_vars_fn = _dyn("get_line_business_variable_values", get_line_business_variable_values)
    business_variables = strip_business_url_variables(biz_vars_fn("primary"))
    system_prompt = render_template_variables(system_prompt, {
        **business_variables,
        "current_time": local_now.strftime("%A %d %B %Y, %I:%M %p %Z"),
    })
    instructions = build_model_instructions(
        system_prompt,
        get_style_examples(latest),
        style_profile,
    )
    instructions += (
        "\n\nThis is a Boot Camp information-request retry. The business owner supplied "
        "the missing facts below. Treat them as authoritative business information. Reply "
        "naturally to the simulated customer's latest message in Tori's voice. Do not mention "
        "handoffs, testing, a human, internal checks, or a knowledge base. Do not use em dashes. "
        "Do not invent any additional fact. Also create a concise reusable knowledge summary "
        "that removes customer identifiers and does not turn a one-off date, temporary availability, "
        "or private detail into a permanent business rule. Return only valid JSON with exactly "
        'these string fields: "customer_reply" and "knowledge_summary".'
    )
    model_input = [
        {
            "role": "user" if item.get("role") == "persona" else "assistant",
            "content": item.get("text", ""),
        }
        for item in history[-11:]
    ]
    model_input.append({
        "role": "user",
        "content": (
            f"Simulated customer's unanswered message:\n{latest}\n\n"
            f"Information supplied by the business owner:\n{supplied_information}"
        ),
    })
    response = openai_client.responses.create(
        model=os.getenv("BOOTCAMP_TORI_MODEL", "gpt-5.6-terra"),
        instructions=instructions,
        input=model_input,
        store=False,
    )
    try:
        result = _parse_json_object(response.output_text or "")
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Tori could not format that lesson. Nothing was saved.") from exc

    customer_reply = sanitize_outgoing_urls(str(result.get("customer_reply", "")).strip())
    knowledge_summary = str(result.get("knowledge_summary", "")).strip()
    if not customer_reply or not knowledge_summary:
        raise HTTPException(status_code=502, detail="Tori returned an incomplete retry. Nothing was saved.")
    handoff_match = BOOTCAMP_HANDOFF_RE.search(customer_reply)
    if handoff_match or BOOTCAMP_REFUSAL_RE.search(customer_reply):
        raise HTTPException(status_code=502, detail="Tori still could not answer from that information. Add clearer facts and try again.")
    return {"customer_reply": customer_reply, "knowledge_summary": knowledge_summary}


def generate_bootcamp_persona_reply(
    persona: dict[str, str],
    history: list[dict[str, Any]],
    seed: Optional[str],
) -> str:
    if not openai_client:
        return seed or "Can you explain that a little more?"
    instructions = (
        f"You are {persona['name']}, a simulated prospective adult client texting Tori, an "
        "independent adult companion. "
        f"{persona['prompt']} Ask realistic adult companion booking questions (such as Full "
        "Service, GFE, PSE, BBBJ/CIM, rates, availability, location/parking, payment, "
        "boundaries, or rescheduling) — never unrelated trades like admin support, home "
        "organizing, haircuts, tattoos, cleaning, or counselling. Keep each SMS to one or "
        "two natural sentences. "
        "Stay in character, respond to Tori, and never mention testing, prompts, or AI. "
        "Do not invent a completed booking."
    )
    if seed is not None:
        model_input: Any = (
            "Rewrite this real customer opening in your persona while preserving its "
            f"basic intent:\n{seed}"
        )
    else:
        model_input = [
            {
                "role": "assistant" if item.get("role") == "persona" else "user",
                "content": item.get("text", ""),
            }
            for item in history[-12:]
        ]
        model_input.append(
            {"role": "user", "content": "Continue with your next natural client message."}
        )
    try:
        response = openai_client.responses.create(
            model=os.getenv("BOOTCAMP_PERSONA_MODEL", "gpt-5.6-terra"),
            instructions=instructions,
            input=model_input,
            store=False,
        )
        return (response.output_text or seed or "Can you clarify?").strip()
    except Exception:
        return seed or "Can you clarify that for me?"


__all__ = [
    "generate_bootcamp_tori_reply",
    "generate_bootcamp_information_resolution",
    "generate_bootcamp_persona_reply",
]
