"""File Ingestion & Parsing Module for Browser Automation Agent.

Supports reading, ingesting, parsing, and context-formatting local test run files,
statutory benchmarks, and search results across JSON, CSV, TSV, Markdown, and Text formats.
"""

import csv
import io
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

logger = logging.getLogger("file_ingestion")

MAX_FILE_SIZE_BYTES = 15 * 1024 * 1024  # 15 MB
MAX_CONTEXT_CHARS = 35000               # 35k chars safe context window allowance


def normalize_path(raw_path: Union[str, Path]) -> Path:
    """Cleans quotation marks, whitespace, and resolves the given path."""
    p_str = str(raw_path).strip().strip("'\"").strip()
    # Expand user home if present
    expanded = os.path.expanduser(p_str)
    return Path(expanded).resolve()


def detect_file_paths(text: Optional[str]) -> List[Path]:
    """Scans freeform text or prompts to identify referenced file paths existing on local disk."""
    if not text:
        return []
    
    found_paths: List[Path] = []
    
    # 1. Quoted paths (Windows or POSIX style)
    quoted_pattern = re.compile(r"""['"]([a-zA-Z]:[\\/][^'"]+?|\/[^'"]+?)['"]""")
    for match in quoted_pattern.finditer(text):
        candidate = normalize_path(match.group(1))
        if candidate.is_file() and candidate not in found_paths:
            found_paths.append(candidate)

    # 2. Windows drive letter paths with extension (unquoted)
    win_pattern = re.compile(r"""\b([a-zA-Z]:\\(?:[^\\/:*?"<>|\r\n\s]+\\)*[^\\/:*?"<>|\r\n\s]+\.(?:json|csv|tsv|md|markdown|txt))\b""", re.IGNORECASE)
    for match in win_pattern.finditer(text):
        candidate = normalize_path(match.group(1))
        if candidate.is_file() and candidate not in found_paths:
            found_paths.append(candidate)

    # 3. Relative or forward-slash paths with supported extensions
    rel_pattern = re.compile(r"""(?:\s|^)([\w\-./\\]+\.(?:json|csv|tsv|md|markdown|txt))(?:\s|[.,;:]|$)""", re.IGNORECASE)
    for match in rel_pattern.finditer(text):
        candidate = normalize_path(match.group(1))
        if candidate.is_file() and candidate not in found_paths:
            found_paths.append(candidate)

    return found_paths


def parse_local_file(
    file_path: Union[str, Path],
    max_size_bytes: int = MAX_FILE_SIZE_BYTES,
    max_context_chars: int = MAX_CONTEXT_CHARS,
) -> Dict[str, Any]:
    """Reads and parses a local file into structured data and context-ready markdown.
    
    Raises:
        FileNotFoundError: If the target file does not exist on disk.
        ValueError: If file size exceeds the safety limit.
    """
    path = normalize_path(file_path)
    if not path.is_file():
        # Fallback check relative to common workspace roots
        alt_legal = Path(r"E:\Projects\Legal") / path.name
        if alt_legal.is_file():
            path = alt_legal
        else:
            raise FileNotFoundError(f"Local file does not exist: {file_path}")

    size = path.stat().st_size
    if size > max_size_bytes:
        raise ValueError(
            f"File '{path.name}' size ({size} bytes) exceeds safety threshold of {max_size_bytes} bytes."
        )

    # Read raw text with UTF-8 / fallback encodings
    raw_bytes = path.read_bytes()
    raw_text = ""
    for enc in ("utf-8-sig", "utf-8", "latin-1", "cp1252"):
        try:
            raw_text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if not raw_text and raw_bytes:
        raw_text = raw_bytes.decode("utf-8", errors="replace")

    raw_text = raw_text.lstrip("\ufeff")

    suffix = path.suffix.lower()
    fmt = "text"
    summary = ""
    parsed_data: Any = None
    formatted_body = ""

    # Parse by extension
    if suffix in (".json",):
        fmt = "json"
        try:
            parsed_data = json.loads(raw_text)
        except json.JSONDecodeError as e:
            parsed_data = {"error": f"JSON parse error: {e}", "raw": raw_text[:2000]}
            summary = f"Malformed JSON file ({len(raw_text)} chars): {e}"
            formatted_body = f"ERROR PARSING JSON: {e}\n\nRaw text preview:\n{raw_text[:2000]}"
        else:
            if isinstance(parsed_data, list):
                count = len(parsed_data)
                keys = list(parsed_data[0].keys()) if count > 0 and isinstance(parsed_data[0], dict) else []
                summary = f"JSON dataset array with {count} item(s)."
                if keys:
                    summary += f" Schema fields: {', '.join(keys[:12])}."
                if len(raw_text) <= max_context_chars:
                    formatted_body = json.dumps(parsed_data, indent=2, ensure_ascii=False)
                else:
                    sample_size = min(count, 25)
                    sample = parsed_data[:sample_size]
                    formatted_body = (
                        f"Showing top {sample_size} of {count} items:\n"
                        f"{json.dumps(sample, indent=2, ensure_ascii=False)}\n\n"
                        f"... [Truncated {count - sample_size} remaining items for token efficiency]"
                    )
            elif isinstance(parsed_data, dict):
                keys = list(parsed_data.keys())
                summary = f"JSON object with {len(keys)} top-level field(s): {', '.join(keys[:15])}."
                if len(raw_text) <= max_context_chars:
                    formatted_body = json.dumps(parsed_data, indent=2, ensure_ascii=False)
                else:
                    formatted_body = json.dumps(parsed_data, indent=2, ensure_ascii=False)[:max_context_chars] + "\n... [Truncated]"
            else:
                summary = f"JSON primitive value ({type(parsed_data).__name__})."
                formatted_body = json.dumps(parsed_data)

    elif suffix in (".csv", ".tsv"):
        fmt = "csv" if suffix == ".csv" else "tsv"
        delim = "\t" if suffix == ".tsv" else ","
        try:
            reader = csv.DictReader(io.StringIO(raw_text), delimiter=delim)
            headers = reader.fieldnames or []
            rows = list(reader)
            count = len(rows)
            summary = f"{fmt.upper()} table containing {count} row(s) and {len(headers)} column(s): {', '.join(headers[:12])}."
            parsed_data = {"columns": headers, "row_count": count, "rows": rows}

            # Generate Markdown table preview
            display_headers = headers[:10]
            header_line = "| # | " + " | ".join(display_headers) + " |"
            sep_line = "|---|" + "|".join(["---" for _ in display_headers]) + "|"
            table_lines = [header_line, sep_line]
            
            sample_rows = rows[:40]
            for i, r in enumerate(sample_rows, start=1):
                cells = [str(r.get(h, "")).replace("\n", " ").replace("|", "\\|")[:80] for h in display_headers]
                table_lines.append(f"| {i} | " + " | ".join(cells) + " |")

            if count > 40:
                table_lines.append(f"\n... [{count - 40} additional rows truncated]")
            formatted_body = "\n".join(table_lines)
        except Exception as e:
            fmt = "text"
            summary = f"Error parsing CSV/TSV ({e}), loaded as plain text."
            parsed_data = {"error": str(e), "text_preview": raw_text[:2000]}
            formatted_body = raw_text[:max_context_chars]

    elif suffix in (".md", ".markdown"):
        fmt = "markdown"
        lines = raw_text.splitlines()
        summary = f"Markdown document with {len(lines)} line(s) ({len(raw_text)} chars)."
        parsed_data = {"lines": len(lines), "characters": len(raw_text)}
        if len(raw_text) <= max_context_chars:
            formatted_body = raw_text
        else:
            formatted_body = raw_text[:max_context_chars] + f"\n\n... [Truncated: showing first {max_context_chars} of {len(raw_text)} chars]"

    else:
        fmt = "text"
        lines = raw_text.splitlines()
        summary = f"Plain text document with {len(lines)} line(s) ({len(raw_text)} chars)."
        parsed_data = {"lines": len(lines), "characters": len(raw_text)}
        if len(raw_text) <= max_context_chars:
            formatted_body = raw_text
        else:
            formatted_body = raw_text[:max_context_chars] + f"\n\n... [Truncated: showing first {max_context_chars} of {len(raw_text)} chars]"

    banner = (
        f"================================================================================\n"
        f"📁 INGESTED LOCAL BENCHMARK / TEST RUN FILE\n"
        f"Target Path: {str(path)}\n"
        f"Filename: {path.name}\n"
        f"Format: {fmt.upper()} | Size: {size} bytes\n"
        f"Summary: {summary}\n"
        f"--------------------------------------------------------------------------------\n"
        f"{formatted_body}\n"
        f"================================================================================\n"
    )

    return {
        "ok": True,
        "path": str(path),
        "filename": path.name,
        "format": fmt,
        "size_bytes": size,
        "summary": summary,
        "data": parsed_data,
        "formatted_context": banner,
        "raw_text": raw_text if len(raw_text) <= 50000 else raw_text[:50000],
    }


def write_local_file(
    file_path: Union[str, Path],
    content: str,
    mode: str = "w",
) -> Dict[str, Any]:
    """Writes or updates a local file on disk with procedural configurations, test results, or scripts.
    
    Creates parent directories automatically if they do not exist.
    """
    path = normalize_path(file_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    
    if mode == "a":
        with path.open("a", encoding="utf-8") as f:
            f.write(content)
    else:
        path.write_text(content, encoding="utf-8")
        
    size = path.stat().st_size
    suffix = path.suffix.lower().lstrip(".") or "txt"
    summary = f"Successfully wrote {len(content)} characters to {path.name} ({size} bytes, mode='{mode}')."
    logger.info("write_local_file: %s", summary)
    
    return {
        "ok": True,
        "path": str(path),
        "filename": path.name,
        "format": suffix,
        "size_bytes": size,
        "summary": summary,
    }

