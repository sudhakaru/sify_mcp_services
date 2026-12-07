"""Work-note template loading, population, and ServiceNow task updates."""

import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

PACKAGED_WORKNOTE_TEMPLATE_FILE = (
    Path(__file__).parent / "templates" / "worknote_templates.json"
)
MOUNTED_WORKNOTE_TEMPLATE_FILE = Path("/app/templates/worknote_templates.json")

WORKNOTE_SERVICENOW_URL_ENV = "WORKNOTE_SERVICENOW_URL"
WORKNOTE_SERVICENOW_USERNAME_ENV = "WORKNOTE_SERVICENOW_USERNAME"
WORKNOTE_SERVICENOW_PASSWORD_ENV = "WORKNOTE_SERVICENOW_PASSWORD"
WORKNOTE_SERVICENOW_TASK_TABLE_ENV = "WORKNOTE_SERVICENOW_TASK_TABLE"
DEFAULT_WORKNOTE_TASK_TABLE = "x_sitl_goinfinit_sify_task"

logger = logging.getLogger(__name__)


def _worknote_template_candidate_paths() -> List[Path]:
    paths: List[Path] = []
    for candidate in (MOUNTED_WORKNOTE_TEMPLATE_FILE, PACKAGED_WORKNOTE_TEMPLATE_FILE):
        if candidate not in paths:
            paths.append(candidate)
    return paths


def load_worknote_templates() -> Dict[str, Dict[str, Any]]:
    """Load work-note templates keyed by template name."""
    for path in _worknote_template_candidate_paths():
        if not path.exists():
            continue
        try:
            with path.open("r", encoding="utf-8") as template_file:
                data = json.load(template_file)
            if isinstance(data, dict):
                return data
            raise ValueError("Work-note templates file must contain a JSON object")
        except Exception as exc:
            logger.warning("Failed to load work-note templates from %s: %s", path, exc)
    return {}


def list_worknote_template_names() -> List[str]:
    """Return available work-note template names."""
    return sorted(load_worknote_templates().keys())


def get_worknote_task_table() -> str:
    """Return the ServiceNow task table used by populate-and-update."""
    return os.getenv(WORKNOTE_SERVICENOW_TASK_TABLE_ENV, DEFAULT_WORKNOTE_TASK_TABLE)


def get_worknote_servicenow_client():
    """
    Build a ServiceNow client for work-note task updates.

    Uses dedicated env vars separate from journal/case tools:
    WORKNOTE_SERVICENOW_URL, WORKNOTE_SERVICENOW_USERNAME,
    WORKNOTE_SERVICENOW_PASSWORD.
    """
    try:
        from servicenow_client import ServiceNowClient
    except ImportError:
        from com.sify.servicenow_client import ServiceNowClient

    return ServiceNowClient(
        base_url=os.getenv(WORKNOTE_SERVICENOW_URL_ENV),
        username=os.getenv(WORKNOTE_SERVICENOW_USERNAME_ENV),
        password=os.getenv(WORKNOTE_SERVICENOW_PASSWORD_ENV),
    )


def _is_null_or_empty(value: Any) -> bool:
    """Return True when a value is None, blank, or the literal string 'null'."""
    if value is None:
        return True
    if isinstance(value, str):
        stripped = value.strip()
        return not stripped or stripped.lower() == "null"
    return False


def populate_worknote_template(
    template_name: str,
    ticket_state: Any,
    blocklist_group_name: Any,
    no_of_indicators_recieved: Any,
    skipped_ips: Any,
    blocking_action_result: Any,
) -> str:
    """Render a work-note template with the provided field values."""
    required_fields = {
        "ticket_state": ticket_state,
        "blocklist_group_name": blocklist_group_name,
        "no_of_indicators_recieved": no_of_indicators_recieved,
        "blocking_action_result": blocking_action_result,
    }
    missing = [name for name, value in required_fields.items() if _is_null_or_empty(value)]
    if missing:
        raise ValueError(
            "The following parameters must not be null or empty: "
            + ", ".join(missing)
        )

    skipped_ips_value = (
        "N/A"
        if skipped_ips is None
        or (isinstance(skipped_ips, str) and not skipped_ips.strip())
        else str(skipped_ips).strip()
    )

    placeholders = {
        "state": str(ticket_state).strip(),
        "blocklist_group_name": str(blocklist_group_name).strip(),
        "no_of_indicators_received": str(no_of_indicators_recieved).strip(),
        "skipped_ips": skipped_ips_value,
        "blocklist_action_result": str(blocking_action_result).strip(),
    }

    templates = load_worknote_templates()
    if template_name not in templates:
        available = ", ".join(templates.keys()) or "(none)"
        raise ValueError(f'Template "{template_name}" not found. Available: {available}')

    template_entry = templates[template_name]
    required_variables = template_entry.get("required_variables", [])
    missing_vars = [name for name in required_variables if not placeholders.get(name)]
    if missing_vars:
        raise ValueError(f"Missing required variables: {', '.join(missing_vars)}")

    content = template_entry["template"]
    for key, value in placeholders.items():
        content = content.replace(f"{{{key}}}", str(value))

    unreplaced = re.findall(r"\{[^}]+\}", content)
    if unreplaced:
        raise ValueError(f"Unreplaced placeholders: {', '.join(sorted(set(unreplaced)))}")

    return content


def populate_and_update_task(
    ticket_sys_id: str,
    template_name: str,
    ticket_state: Any,
    blocklist_group_name: Any,
    no_of_indicators_recieved: Any,
    skipped_ips: Any,
    blocking_action_result: Any,
    servicenow_client=None,
    table: Optional[str] = None,
) -> Dict[str, Any]:
    """Populate a work-note template and PATCH the ServiceNow task record."""
    client = servicenow_client or get_worknote_servicenow_client()
    table_name = table or get_worknote_task_table()
    work_notes = populate_worknote_template(
        template_name,
        ticket_state,
        blocklist_group_name,
        no_of_indicators_recieved,
        skipped_ips,
        blocking_action_result,
    )
    response_data = client.update_task_record(
        ticket_sys_id,
        str(ticket_state).strip(),
        work_notes,
        table=table_name,
    )

    return {
        "success": True,
        "message": f"Ticket {ticket_sys_id} updated successfully",
        "ticket_sys_id": ticket_sys_id,
        "template_name": template_name,
        "work_notes": work_notes,
        "result": response_data.get("result", response_data),
    }
