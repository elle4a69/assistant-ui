import asyncio
import json
import logging
import os
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse
import httpx

logger = logging.getLogger("memory_client")

MEMORY_BASE_URL = os.environ.get("MEMORY_SERVICE_URL", "http://127.0.0.1:7777").rstrip("/")
DEFAULT_TIMEOUT = 1.5


def extract_domain(url_or_text: Optional[str]) -> str:
    """Extract clean domain/hostname from a URL or text."""
    if not url_or_text:
        return ""
    text = str(url_or_text).strip()
    if "://" in text:
        try:
            parsed = urlparse(text)
            return parsed.netloc.lower().split(":")[0]
        except Exception:
            pass
    # Regex fallback for domain-like strings (e.g. austlii.edu.au, google.com)
    m = re.search(r"([a-zA-Z0-9-]+\.(?:com|org|edu|gov|net|io|au|uk|nz)(?:\.[a-zA-Z]{2})?)", text)
    if m:
        return m.group(1).lower()
    return ""


async def recall_site_memory(domain: str, goal: str, timeout: float = DEFAULT_TIMEOUT) -> str:
    """
    Search port 7777 MCP Memory Service for site-specific playbooks and past procedures.
    Returns formatted <SITE_PLAYBOOK> XML string or empty string.
    """
    query_parts = []
    if domain:
        query_parts.append(domain)
    if goal:
        query_parts.append(goal)
    query = " ".join(query_parts).strip()
    if not query:
        return ""

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                f"{MEMORY_BASE_URL}/api/search",
                json={
                    "query": query,
                    "n_results": 3,
                    "similarity_threshold": 0.70,
                },
            )
            if resp.status_code == 200:
                data = resp.json()
                results = data.get("results") or []
                if not results:
                    return ""

                playbook_lines = [
                    "<SITE_PLAYBOOK>",
                    f"Recalled {len(results)} relevant past learning(s) from persistent memory for {domain or 'current context'}:",
                ]
                for idx, r in enumerate(results, 1):
                    mem = r.get("memory") or {}
                    content = mem.get("content") or r.get("content") or ""
                    score = r.get("similarity_score")
                    score_str = f" [relevance: {score:.2f}]" if score is not None else ""
                    playbook_lines.append(f"{idx}.{score_str} {content.strip()}")
                playbook_lines.append("Use these site patterns, selectors, and instructions to guide your navigation.")
                playbook_lines.append("</SITE_PLAYBOOK>")
                return "\n".join(playbook_lines)
    except httpx.TimeoutException:
        logger.debug("Memory recall timed out after %ss for %s", timeout, query)
    except Exception as e:
        logger.warning("Memory recall failed for %s: %s", query, e)
    return ""


async def store_site_memory(
    domain: str,
    goal: str,
    summary: str,
    actions: Optional[List[Any]] = None,
    metadata: Optional[Dict[str, Any]] = None,
    timeout: float = 3.0,
) -> Optional[dict]:
    """
    Persist a learned procedure or site observation to port 7777 MCP Memory Service.
    Tags with domain, ag:browser-agent, project:browser-automation, and workflow.
    """
    if not summary and not actions:
        return None

    clean_domain = domain.strip().lower() if domain else ""
    tags = ["ag:browser-agent", "project:browser-automation", "workflow"]
    if clean_domain:
        tags.append(f"domain:{clean_domain}")

    action_summary = ""
    if actions:
        try:
            types = [a.get("type", "act") for a in actions if isinstance(a, dict)]
            action_summary = f" (Actions executed: {', '.join(types[:10])})"
        except Exception:
            pass

    content = f"Procedure for '{goal or 'task'}' on {clean_domain or 'browser'}: {summary.strip()}{action_summary}"

    meta = {
        "domain": clean_domain,
        "goal": goal,
        "summary": summary,
        "action_count": len(actions or []),
    }
    if metadata:
        meta.update(metadata)

    payload = {
        "content": content,
        "tags": tags,
        "memory_type": "procedure",
        "metadata": meta,
    }

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                f"{MEMORY_BASE_URL}/api/memories",
                json=payload,
                headers={"X-Agent-ID": "browser-agent", "Content-Type": "application/json"},
            )
            if resp.status_code == 200:
                result = resp.json()
                logger.info("Successfully persisted memory to port 7777: %s", result.get("content_hash"))
                return result
            else:
                logger.warning("Failed to store memory: HTTP %s %s", resp.status_code, resp.text[:200])
    except Exception as e:
        logger.warning("Error storing memory on port 7777: %s", e)
    return None
