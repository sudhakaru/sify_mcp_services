"""FLT template loading and lookup for update-case comments."""

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

PACKAGED_FLT_TEMPLATE_FILE = Path(__file__).parent / "templates" / "flt_template.json"
MOUNTED_FLT_TEMPLATE_FILE = Path("/app/templates/flt_template.json")


def _flt_template_candidate_paths() -> List[Path]:
    paths: List[Path] = []
    for candidate in (PACKAGED_FLT_TEMPLATE_FILE, MOUNTED_FLT_TEMPLATE_FILE):
        if candidate not in paths:
            paths.append(candidate)
    return paths


def load_flt_templates() -> List[Dict[str, Any]]:
    """Load FLT template entries from file (single object or array)."""
    for path in _flt_template_candidate_paths():
        if not path.exists():
            continue
        try:
            with path.open("r", encoding="utf-8") as template_file:
                data = json.load(template_file)
            if isinstance(data, list):
                return [item for item in data if isinstance(item, dict)]
            if isinstance(data, dict):
                return [data]
        except Exception as exc:
            logging.warning("Failed to load FLT templates from %s: %s", path, exc)
    return []


def _extract_template_content(entry: Dict[str, Any]) -> Optional[str]:
    for key in ("template_content", "content"):
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def resolve_flt_template_by_name(template_name: str) -> str:
    """Look up template_content by template_name from flt_template.json."""
    if not template_name or not template_name.strip():
        raise ValueError("template_name is required")

    name = template_name.strip()
    for entry in load_flt_templates():
        entry_name = entry.get("template_name") or entry.get("name")
        if entry_name == name:
            content = _extract_template_content(entry)
            if content:
                return content
            raise ValueError(f"FLT template '{name}' has no template_content")

    raise ValueError(f"FLT template not found: {name}")


def build_update_case_payload(
    case_number: str,
    comments: str,
    state: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Build ServiceNow updateCase payload.

    The comments field is treated as an FLT template_name; the resolved
    template_content is sent as comments to ServiceNow.
    """
    resolved_comments = resolve_flt_template_by_name(comments)
    payload: Dict[str, Any] = {
        "caseNumber": case_number,
        "comments": resolved_comments,
    }
    if state is not None and str(state).strip():
        payload["state"] = str(state).strip()
    return payload
