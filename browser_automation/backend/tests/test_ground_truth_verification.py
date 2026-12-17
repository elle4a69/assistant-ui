"""End-to-End Verification Test for Ground-Truth Legal Research & Procedural Self-Healing.

Verifies:
1. File ingestion (JSON & CSV benchmarks) via parser, read endpoint, and upload endpoint.
2. Ingestion into Agent turn context (prepare_turn).
3. Ground-Truth Verification Charter in system prompts.
4. Procedural Self-Healing actions (write_file, update_template, update_procedure_memory, save_automation).
5. Ground-Truth Audit Matrix synthesis.
"""

import asyncio
import json
import os
import sys
from pathlib import Path
import pytest

# Ensure backend directory is in sys.path
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from file_ingestion import parse_local_file, detect_file_paths, write_local_file, normalize_path
from server import app, SYSTEM_PROMPT, AgentChatIn, prepare_turn, finish_turn, db
from automation import SYSTEM_PROMPT as AUTO_SYSTEM_PROMPT


@pytest.fixture
def sample_test_run_file(tmp_path):
    """Creates a realistic legal research test run JSON file."""
    data = {
        "run_id": "test_run_corp_law_001",
        "timestamp": "2026-11-17T03:00:00Z",
        "benchmark_target": {
            "statute": "Corporations Act 2001 (Cth)",
            "provision": "Section 180",
            "subject": "Care and diligence - directors' and other officers' duties",
            "jurisdiction": "Commonwealth",
        },
        "programmatic_search_results": [
            {
                "rank": 1,
                "citation": "Australian Securities and Investments Commission v Cassimatis (No 8) [2016] FCA 1023",
                "court": "Federal Court of Australia",
                "year": 2016,
                "relevance_score": 0.94,
                "key_finding": "Directors breached s 180(1) by causing or permitting company to engage in inappropriate lending.",
            },
            {
                "rank": 2,
                "citation": "Vines v Australian Securities and Investments Commission (2007) 73 NSWLR 451; [2007] NSWCA 75",
                "court": "NSW Court of Appeal",
                "year": 2007,
                "relevance_score": 0.89,
                "key_finding": "Standard of care required of a chief financial officer under s 180(1).",
            },
            {
                "rank": 3,
                "citation": "Australian Securities and Investments Commission v Healey [2011] FCA 717; (2011) 196 FCR 291",
                "court": "Federal Court of Australia",
                "year": 2011,
                "relevance_score": 0.86,
                "key_finding": "Centro case: Directors cannot substitute reliance on advisers for own review of financial statements.",
            }
        ],
        "expected_leading_authorities": [
            "Australian Securities and Investments Commission v Cassimatis (No 8) [2016] FCA 1023",
            "Vines v Australian Securities and Investments Commission [2007] NSWCA 75",
            "Australian Securities and Investments Commission v Healey [2011] FCA 717",
            "Shafron v Australian Securities and Investments Commission [2012] HCA 18"
        ]
    }
    file_path = tmp_path / "corp_law_test_run.json"
    file_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return file_path


@pytest.fixture
def sample_csv_benchmark(tmp_path):
    """Creates a sample benchmark CSV file."""
    csv_content = """section,leading_case,citation,key_topic
s 180,ASIC v Cassimatis,[2016] FCA 1023,Duty of care and diligence
s 181,ASIC v Adler,[2002] NSWSC 171,Good faith and best interests
s 182,R v Byrnes,(1995) 183 CLR 501,Improper use of position
s 183,Chew v R,(1992) 173 CLR 626,Improper use of information
"""
    file_path = tmp_path / "corp_law_benchmark.csv"
    file_path.write_text(csv_content, encoding="utf-8")
    return file_path


def test_parse_json_file(sample_test_run_file):
    """Tests parsing of JSON test run benchmark file."""
    res = parse_local_file(sample_test_run_file)
    assert res["ok"] is True
    assert res["format"] == "json"
    assert "Corporations Act 2001 (Cth)" in res["formatted_context"]
    assert "Australian Securities and Investments Commission v Cassimatis" in res["formatted_context"]
    assert res["size_bytes"] > 0


def test_parse_csv_file(sample_csv_benchmark):
    """Tests parsing of CSV benchmark file."""
    res = parse_local_file(sample_csv_benchmark)
    assert res["ok"] is True
    assert res["format"] == "csv"
    assert res["data"]["row_count"] == 4
    assert "s 180" in res["formatted_context"]
    assert "ASIC v Cassimatis" in res["formatted_context"]


def test_detect_file_paths(sample_test_run_file, sample_csv_benchmark):
    """Tests detection of local file paths in user text."""
    prompt = f"Please check the benchmark file '{sample_test_run_file}' and compare with {sample_csv_benchmark} on AustLII."
    detected = detect_file_paths(prompt)
    assert len(detected) == 2
    assert sample_test_run_file in detected
    assert sample_csv_benchmark in detected


def test_write_local_file(tmp_path):
    """Tests writing and updating local file on disk."""
    out_file = tmp_path / "audit_matrix.md"
    content = "# AustLII Ground-Truth Verification Matrix\n| Provision | Live Result | Status |\n| s 180 | ASIC v Cassimatis | MATCH |"
    res = write_local_file(out_file, content)
    assert res["ok"] is True
    assert out_file.exists()
    assert out_file.read_text(encoding="utf-8") == content


def test_system_prompt_charters():
    """Verifies that the Ground-Truth Verification and Self-Healing charters are embedded."""
    assert "Ground-Truth Verification & Empirical Auditing Charter" in SYSTEM_PROMPT
    assert "Ground-Truth Audit Matrix" in SYSTEM_PROMPT
    assert "MATCH" in SYSTEM_PROMPT
    assert "DISCREPANCY" in SYSTEM_PROMPT
    assert "Self-Healing & Procedural Evolution Charter" in SYSTEM_PROMPT
    assert "read_file" in SYSTEM_PROMPT
    assert "write_file" in SYSTEM_PROMPT
    assert "update_template" in SYSTEM_PROMPT
    assert "update_procedure_memory" in SYSTEM_PROMPT
    assert "save_automation" in SYSTEM_PROMPT

    # Check automation.py prompt
    assert "Ground-Truth Verification & Empirical Auditing Charter" in AUTO_SYSTEM_PROMPT
    assert "Self-Healing & Procedural Evolution Charter" in AUTO_SYSTEM_PROMPT


def test_prepare_turn_file_ingestion(sample_test_run_file):
    """Verifies prepare_turn ingests local benchmark file into LLM messages."""
    async def _test():
        payload = AgentChatIn(
            session_id="test_sess_gt_001",
            message=f"Please verify this test run on AustLII: {sample_test_run_file}",
            page_state={
                "url": "https://www.austlii.edu.au",
                "title": "AustLII - Australasian Legal Information Institute",
                "page_text": "AustLII Databases: Search Legislation and Cases",
                "elements": [{"ref": "ref_search", "tag": "input", "label": "Search AustLII"}]
            }
        )
        messages, path = await prepare_turn(payload)
        
        # Assert system prompt is present
        assert messages[0]["role"] == "system"
        assert "Ground-Truth Verification & Empirical Auditing Charter" in messages[0]["content"]

        # Assert ingested file data is present in user message content
        user_msg = messages[-1]["content"]
        assert "📁 INGESTED LOCAL BENCHMARK / TEST RUN FILE" in user_msg
        assert "Corporations Act 2001 (Cth)" in user_msg
        assert "Cassimatis" in user_msg

    asyncio.run(_test())


def test_procedural_self_healing_execution(tmp_path):
    """Verifies that finish_turn executes procedural self-healing actions emitted by the agent."""
    async def _test():
        audit_file = tmp_path / "self_healed_audit_matrix.md"
        
        agent_output_json = {
            "say": "Observed that AustLII Noteup query format requires section qualification. Updating search template and saving audit matrix.",
            "actions": [
                {
                    "type": "write_file",
                    "path": str(audit_file),
                    "content": "| Provision | Programmatic Result | Live DOM Result | Match Status | Evidence Link |\n| s 180 | ASIC v Cassimatis [2016] FCA 1023 | ASIC v Cassimatis [2016] FCA 1023 | MATCH | http://classic.austlii.edu.au/au/cases/cth/FCA/2016/1023.html |",
                    "mode": "w"
                },
                {
                    "type": "update_template",
                    "name": "AustLII Section Noteup Procedure",
                    "url": "https://www.austlii.edu.au",
                    "fields": [{"label": "Search Terms", "selector": "#query", "type": "text"}],
                    "notes": "Qualified section noteup query: 'Corporations Act 2001' AND '180'"
                },
                {
                    "type": "save_automation",
                    "name": "AustLII Statutory Audit Workflow",
                    "start_url": "https://www.austlii.edu.au",
                    "task": "Perform statutory noteup audit for Corporations Act s 180",
                    "steps": [{"type": "navigate", "url": "https://www.austlii.edu.au"}]
                }
            ],
            "continue": False
        }

        payload = AgentChatIn(
            session_id="test_sess_heal_002",
            message="Finalize verification and update procedures.",
            page_state={"url": "https://www.austlii.edu.au", "title": "AustLII"}
        )
        
        result = await finish_turn(payload, json.dumps(agent_output_json), path="https://www.austlii.edu.au")
        
        # 1. Check file was written
        assert audit_file.exists()
        assert "ASIC v Cassimatis" in audit_file.read_text(encoding="utf-8")

        # 2. Check template was saved in db
        tpl = await db.templates.find_one({"name": "AustLII Section Noteup Procedure"})
        assert tpl is not None
        assert tpl["url"] == "https://www.austlii.edu.au"

        # 3. Check automation was saved in db
        auto = await db.automations.find_one({"name": "AustLII Statutory Audit Workflow"})
        assert auto is not None
        assert "Corporations Act" in auto["task"]

    asyncio.run(_test())


def test_file_api_endpoints(sample_test_run_file, tmp_path):
    """Verifies POST /api/files/read, POST /api/files/upload, and POST /api/files/write."""
    from fastapi.testclient import TestClient
    client = TestClient(app)

    # 1. Test /api/files/read
    res_read = client.post("/api/files/read", json={"path": str(sample_test_run_file)})
    assert res_read.status_code == 200
    read_data = res_read.json()
    assert read_data["ok"] is True
    assert read_data["format"] == "json"
    assert "Corporations Act 2001 (Cth)" in read_data["formatted_context"]

    # 2. Test /api/files/upload
    csv_bytes = b"section,case\ns 180,ASIC v Cassimatis\ns 181,ASIC v Adler\n"
    res_upload = client.post(
        "/api/files/upload",
        files={"file": ("uploaded_cases.csv", csv_bytes, "text/csv")},
        data={"session_id": "test_sess_upload_001"}
    )
    assert res_upload.status_code == 200
    upload_data = res_upload.json()
    assert upload_data["ok"] is True
    assert upload_data["format"] == "csv"
    assert upload_data["data"]["row_count"] == 2

    # 3. Test /api/files/write
    dest_path = tmp_path / "api_written_audit.md"
    res_write = client.post("/api/files/write", json={
        "path": str(dest_path),
        "content": "# Live AustLII Cross-Check Matrix\n| Provision | Live Result | Status |\n| s 180 | ASIC v Cassimatis [2016] FCA 1023 | MATCH |"
    })
    assert res_write.status_code == 200
    write_data = res_write.json()
    assert write_data["ok"] is True
    assert dest_path.exists()
    assert "ASIC v Cassimatis" in dest_path.read_text(encoding="utf-8")


