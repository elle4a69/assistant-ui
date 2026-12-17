import pytest
import requests
import os
import hashlib
import json

BACKEND_URL = "http://127.0.0.1:8350"
MEMORY_URL = "http://127.0.0.1:7777"


def test_agent_chat_user_turn_response():
    """Verify 2-way chat endpoint returns intelligent turn response for USER messages."""
    payload = {
        "session_id": f"sess_test_{os.urandom(4).hex()}",
        "message": "Hello Aether, summarize what you can do on this page.",
        "page_state": {
            "url": "https://www.austlii.edu.au/",
            "title": "AustLII: Australasian Legal Information Institute",
            "page_text": "Australasian Legal Information Institute (AustLII) provides free, open access to Australian legal materials.",
            "elements": [
                {"ref": "e1", "tag": "input", "type": "text", "label": "Search AustLII", "value": ""},
                {"ref": "e2", "tag": "button", "label": "Search"}
            ]
        },
        "sender": "USER"
    }

    resp = requests.post(f"{BACKEND_URL}/api/agent/chat", json=payload, timeout=25)
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
    data = resp.json()
    assert "say" in data, "Response must include 'say' string"
    assert len(data["say"].strip()) > 0, "Agent 'say' must not be empty"
    assert isinstance(data.get("actions"), list), "Actions must be a list"
    assert "continue" in data, "Response must include 'continue' boolean"


def test_document_upload_and_agent_ingestion():
    """Verify document upload endpoint and subsequent agent chat ingestion with file_path."""
    sample_content = json.dumps({
        "case_name": "Mabo v Queensland (No 2)",
        "citation": "[1992] HCA 23",
        "benchmark_query": "native title doctrine terra nullius"
    }, indent=2)

    upload_resp = requests.post(
        f"{BACKEND_URL}/api/files/upload",
        files={"file": ("benchmark_test.json", sample_content.encode("utf-8"), "application/json")},
        timeout=15
    )
    assert upload_resp.status_code == 200, f"Upload failed: {upload_resp.text}"
    upload_data = upload_resp.json()
    assert upload_data.get("ok") is True
    file_path = upload_data.get("path")
    assert file_path and os.path.exists(file_path)

    # Now verify agent chat turn with this attached file
    chat_payload = {
        "session_id": f"sess_doc_{os.urandom(4).hex()}",
        "message": "Inspect this attached benchmark file and confirm the case name.",
        "file_path": file_path,
        "page_state": {
            "url": "https://www.austlii.edu.au/",
            "title": "AustLII Search",
            "page_text": "AustLII Legal Research",
            "elements": []
        },
        "sender": "USER"
    }
    chat_resp = requests.post(f"{BACKEND_URL}/api/agent/chat", json=chat_payload, timeout=30)
    assert chat_resp.status_code == 200, f"Chat with document failed: {chat_resp.text}"
    chat_data = chat_resp.json()
    assert "say" in chat_data
    # The agent should reference Mabo or the case name from the attached benchmark
    assert any(term in chat_data["say"].lower() for term in ["mabo", "queensland", "1992", "case"])


def test_memory_service_live_integration():
    """Verify backend and port 7777 memory service recall past learned procedures."""
    search_payload = {
        "query": "AustLII search procedure",
        "n_results": 2
    }
    resp = requests.post(f"{MEMORY_URL}/api/search", json=search_payload, timeout=5)
    assert resp.status_code == 200
    data = resp.json()
    assert "results" in data


def test_extension_file_integrity_across_directories():
    """Verify that panel.html, panel.js, panel.css are in sync across loaded paths."""
    base_dir = r"E:\Projects\Browser_Automation\extension"
    chrome_dir = r"E:\Downloads\aether-pilot-extension (1)\aether-pilot"

    for fname in ["panel.html", "panel.js", "panel.css"]:
        src_path = os.path.join(base_dir, fname)
        target_path = os.path.join(chrome_dir, fname)
        assert os.path.exists(target_path), f"Missing file in unpacked extension directory: {target_path}"

        src_hash = hashlib.md5(open(src_path, "rb").read()).hexdigest()
        target_hash = hashlib.md5(open(target_path, "rb").read()).hexdigest()
        assert src_hash == target_hash, f"Hash mismatch for {fname} between {src_path} and {target_path}"
