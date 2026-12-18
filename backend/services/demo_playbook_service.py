"""Fail-closed loader for Rachel's 9-stage Demo Walkthrough Playbook.

Reads `backend/data/rachel_demo_playbook.json` as the single source of truth
for Rachel's interactive demo walkthrough script and compact prompt mind map.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

DEMO_PLAYBOOK_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "rachel_demo_playbook.json"
)


def load_demo_playbook(path: Optional[Path] = None) -> Dict[str, Any]:
    """Load and validate Rachel's demo walkthrough playbook JSON. Fails closed on error."""
    target = path or DEMO_PLAYBOOK_PATH
    try:
        raw = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"Rachel demo playbook file missing or unreadable: {target}") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise RuntimeError(f"Rachel demo playbook file contains invalid JSON: {target}") from exc

    if not isinstance(data, dict):
        raise RuntimeError("Rachel demo playbook root must be a JSON object.")

    for required_key in ("version", "persona_rules", "mind_map", "stages"):
        if required_key not in data:
            raise RuntimeError(f"Rachel demo playbook missing required key '{required_key}'.")

    if not isinstance(data["persona_rules"], dict):
        raise RuntimeError("Rachel demo playbook 'persona_rules' must be a JSON object.")
    if not isinstance(data["mind_map"], list) or not data["mind_map"]:
        raise RuntimeError("Rachel demo playbook 'mind_map' must be a non-empty list.")
    if not isinstance(data["stages"], list) or not data["stages"]:
        raise RuntimeError("Rachel demo playbook 'stages' must be a non-empty list.")

    return data


def get_demo_playbook_index(path: Optional[Path] = None) -> Dict[str, Any]:
    """Return a concise mind-map index of all walkthrough stages."""
    data = load_demo_playbook(path=path)
    return {
        "version": data["version"],
        "persona_rules": data["persona_rules"],
        "stage_count": len(data["stages"]),
        "mind_map": data["mind_map"],
    }


def get_demo_playbook_stage(stage: str, path: Optional[Path] = None) -> Dict[str, Any]:
    """Resolve a walkthrough stage by exact id, order number string ('1'..'9'), or 'index'.

    Fails closed with ValueError if the requested stage is empty or unknown.
    """
    clean = (stage or "").strip().lower()
    if not clean:
        raise ValueError("Demo playbook stage identifier must not be empty.")

    if clean == "index":
        return get_demo_playbook_index(path=path)

    data = load_demo_playbook(path=path)
    stages: List[Dict[str, Any]] = data["stages"]
    valid_ids: List[str] = []

    for item in stages:
        if not isinstance(item, dict):
            continue
        stage_id = str(item.get("id") or "").strip().lower()
        order_str = str(item.get("order") or "").strip()
        if stage_id:
            valid_ids.append(stage_id)
        if clean == stage_id or (order_str and clean == order_str):
            result = dict(item)
            result["persona_rules"] = data["persona_rules"]
            return result

    raise ValueError(
        f"Unknown demo playbook stage '{stage}'. Valid stages: index, {', '.join(valid_ids)}"
    )


def render_demo_mind_map_for_prompt(path: Optional[Path] = None) -> str:
    """Render a compact ~12-line mind-map index for USER_SYSTEM_PROMPT injection."""
    data = load_demo_playbook(path=path)
    lines: List[str] = [
        "INTERACTIVE DEMO WALKTHROUGH MIND MAP (9 stages — call get_demo_walkthrough_script for exact script):"
    ]
    for item in data["mind_map"]:
        order = item.get("order")
        stage_id = item.get("id")
        title = item.get("title")
        route = item.get("target_route")
        action = item.get("demo_sandbox_action")
        click_ref = item.get("optional_click_ref")
        meta_parts: List[str] = [str(route)]
        if click_ref:
            meta_parts.append(f"click: {click_ref}")
        if action:
            meta_parts.append(f"demo: {action}")
        lines.append(f"{order}. {stage_id} ({' | '.join(meta_parts)}) — {title}")
    return "\n".join(lines)


__all__ = [
    "DEMO_PLAYBOOK_PATH",
    "load_demo_playbook",
    "get_demo_playbook_index",
    "get_demo_playbook_stage",
    "render_demo_mind_map_for_prompt",
]
