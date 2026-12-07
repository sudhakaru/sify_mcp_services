"""SU reachability evaluation from WirelessSnmpDetails-SU journal entries."""

import re
from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable, Dict, Optional, Union
from zoneinfo import ZoneInfo

CASE_CREATED_TIMEZONE = ZoneInfo("Asia/Kolkata")
CASE_CREATED_TIMEZONE_NAME = "Asia/Kolkata"

# Default uptime buffer: compare against current time minus this many minutes.
DEFAULT_BUFFER_MINUTES = 15

WIRELESS_SNMP_SU_COMMAND = "WirelessSnmpDetails-SU"

WORK_NOTE_UNREACHABLE = (
    "AI agent has tried to run Guided-FLT but has faced interruption during the execution"
)
WORK_NOTE_UNKNOWN = "SU ethernet status unknown - proceeding with manual intervention"

_UPTIME_PARTS = (
    (r"(\d+)\s*days?", 86400),
    (r"(\d+)\s*hrs?", 3600),
    (r"(\d+)\s*hours?", 3600),
    (r"(\d+)\s*mins?", 60),
    (r"(\d+)\s*minutes?", 60),
    (r"(\d+)\s*secs?", 1),
    (r"(\d+)\s*seconds?", 1),
)


def parse_uptime_to_timedelta(uptime: str) -> timedelta:
    """Parse SNMP uptime text such as '18 days, 14 hrs, 50 mins, 48 secs'."""
    if not uptime or not str(uptime).strip():
        raise ValueError("Uptime is empty")

    total_seconds = 0
    for pattern, multiplier in _UPTIME_PARTS:
        match = re.search(pattern, uptime, re.IGNORECASE)
        if match:
            total_seconds += int(match.group(1)) * multiplier

    if total_seconds <= 0:
        raise ValueError(f"Could not parse uptime: {uptime}")
    return timedelta(seconds=total_seconds)


def _comparison_reference_time(reference_time: Optional[datetime] = None) -> datetime:
    """Return the comparison 'now' timestamp in IST."""
    if reference_time is None:
        return datetime.now(CASE_CREATED_TIMEZONE)
    if reference_time.tzinfo is None:
        return reference_time.replace(tzinfo=CASE_CREATED_TIMEZONE)
    return reference_time.astimezone(CASE_CREATED_TIMEZONE)


def _resolve_reference_window(
    buffer_minutes: Optional[int] = None,
    reference_window: Optional[timedelta] = None,
) -> timedelta:
    """Resolve the uptime comparison window from minutes or an explicit timedelta."""
    if reference_window is not None:
        if reference_window.total_seconds() <= 0:
            raise ValueError("reference_window must be greater than zero")
        return reference_window

    minutes = DEFAULT_BUFFER_MINUTES if buffer_minutes is None else buffer_minutes
    if not isinstance(minutes, int) or isinstance(minutes, bool) or minutes <= 0:
        raise ValueError(f"buffer_minutes must be a positive integer, got: {buffer_minutes!r}")
    return timedelta(minutes=minutes)


def compare_uptime_to_reference_window(
    uptime: str,
    reference_time: Optional[datetime] = None,
    buffer_minutes: int = DEFAULT_BUFFER_MINUTES,
    reference_window: Optional[timedelta] = None,
) -> Dict[str, Any]:
    """
    Compare SU uptime against current time minus ``buffer_minutes`` (default 15).

    ``uptime_less_than_case_age`` is True when uptime duration is less than the
    buffer window, otherwise False.
    """
    window = _resolve_reference_window(
        buffer_minutes=buffer_minutes,
        reference_window=reference_window,
    )
    now = _comparison_reference_time(reference_time)
    reference_point = now - window
    uptime_duration = parse_uptime_to_timedelta(uptime)

    uptime_greater = uptime_duration > window
    uptime_less = uptime_duration < window
    return {
        "uptime": uptime,
        "uptime_seconds": int(uptime_duration.total_seconds()),
        "buffer_minutes": int(window.total_seconds() // 60),
        "case_age_seconds": int(window.total_seconds()),
        "reference_window_seconds": int(window.total_seconds()),
        "reference_point": reference_point.isoformat(sep=" "),
        "uptime_greater_than_case_age": uptime_greater,
        "uptime_less_than_case_age": uptime_less,
        "comparison_time": now.isoformat(sep=" "),
        "comparison_timezone": CASE_CREATED_TIMEZONE_NAME,
    }


def _normalize_ethernet_status(ethernet_status: Optional[str]) -> str:
    if not ethernet_status or not str(ethernet_status).strip():
        return "unknown"
    return str(ethernet_status).strip().lower()


def evaluate_su_reachability(
    ethernet_status: Optional[str],
    uptime: Optional[str],
) -> Dict[str, str]:
    """
    Evaluate SU reachability from ethernet status and uptime.

    Returns dict with ``evaluation`` and ``work_note`` keys.
    """
    status_norm = _normalize_ethernet_status(ethernet_status)

    if status_norm in ("up", "down"):
        uptime_display = uptime.strip() if uptime and str(uptime).strip() else "unknown"
        return {
            "evaluation": status_norm,
            "work_note": f"SU ethernet status {status_norm} and {uptime_display}",
        }

    return {
        "evaluation": "unknown",
        "work_note": WORK_NOTE_UNKNOWN,
    }


def _extract_su_variables(entry: Dict[str, Any]) -> Dict[str, Optional[str]]:
    variables = entry.get("variables") or {}
    return {
        "ethernet_status": variables.get("ethernet_status"),
        "speed": variables.get("speed"),
        "duplex": variables.get("duplex"),
        "uptime": variables.get("uptime"),
    }


def build_su_reachability_from_journal_result(
    case_number: str,
    journal_result: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Build su_reachability response from a get_journal_entries-style payload.
    """
    command = journal_result.get("command", WIRELESS_SNMP_SU_COMMAND)
    journal_status = journal_result.get("status", "error")

    base: Dict[str, Any] = {
        "case_number": case_number,
        "command": command,
        "journal_status": journal_status,
    }

    if journal_status != "success":
        return {
            **base,
            "status": "unreachable",
            "reachable": False,
            "ethernet_status": None,
            "speed": None,
            "duplex": None,
            "uptime": None,
            "evaluation": "unreachable",
            "work_note": WORK_NOTE_UNREACHABLE,
            "message": journal_result.get("message") or journal_result.get("error"),
            "entry": None,
        }

    entries = journal_result.get("entries") or []
    if not entries:
        return {
            **base,
            "status": "unreachable",
            "reachable": False,
            "ethernet_status": None,
            "speed": None,
            "duplex": None,
            "uptime": None,
            "evaluation": "unreachable",
            "work_note": WORK_NOTE_UNREACHABLE,
            "message": "No WirelessSnmpDetails-SU journal entry found.",
            "entry": None,
        }

    entry = entries[0]
    su_vars = _extract_su_variables(entry)
    evaluation = evaluate_su_reachability(
        su_vars["ethernet_status"],
        su_vars["uptime"],
    )

    return {
        **base,
        "status": "success",
        "reachable": True,
        "ethernet_status": su_vars["ethernet_status"],
        "speed": su_vars["speed"],
        "duplex": su_vars["duplex"],
        "uptime": su_vars["uptime"],
        "evaluation": evaluation["evaluation"],
        "work_note": evaluation["work_note"],
        "sys_created_on": entry.get("sys_created_on"),
        "sys_created_by": entry.get("sys_created_by"),
        "template_id": entry.get("template_id"),
        "entry": {
            "command": entry.get("command"),
            "variables": entry.get("variables", {}),
            "sys_created_on": entry.get("sys_created_on"),
        },
    }


def _comparison_fields(
    uptime_less_than_case_age: Optional[bool] = None,
    case_age_seconds: Optional[int] = None,
    comparison: Optional[Dict[str, Any]] = None,
    comparison_error: Optional[str] = None,
) -> Dict[str, Any]:
    fields: Dict[str, Any] = {
        "uptime_less_than_case_age": uptime_less_than_case_age,
        "case_age_seconds": case_age_seconds,
        "comparison": comparison,
    }
    if comparison_error:
        fields["comparison_error"] = comparison_error
    return fields


async def execute_su_reachability(
    case_number: str,
    get_journal_entries_result_fn: Callable[..., Union[Dict[str, Any], Awaitable[Dict[str, Any]]]],
    use_servicenow: bool = True,
    buffer_minutes: int = DEFAULT_BUFFER_MINUTES,
) -> Dict[str, Any]:
    """
    Evaluate SU reachability and compare uptime against current time minus ``buffer_minutes``.
    """
    journal_result = get_journal_entries_result_fn(
        case_number,
        WIRELESS_SNMP_SU_COMMAND,
        use_servicenow,
    )
    if hasattr(journal_result, "__await__"):
        journal_result = await journal_result

    result = build_su_reachability_from_journal_result(case_number, journal_result)
    result.update(_comparison_fields())

    if result.get("status") != "success":
        return result

    uptime = result.get("uptime")
    if not uptime or not str(uptime).strip():
        result.update(
            _comparison_fields(
                comparison_error="SU uptime is missing from WirelessSnmpDetails-SU journal entry.",
            )
        )
        return result

    try:
        comparison = compare_uptime_to_reference_window(
            uptime,
            buffer_minutes=buffer_minutes,
        )
        result.update(
            _comparison_fields(
                uptime_less_than_case_age=comparison["uptime_less_than_case_age"],
                case_age_seconds=comparison["case_age_seconds"],
                comparison=comparison,
            )
        )
    except Exception as exc:
        result.update(_comparison_fields(comparison_error=str(exc)))

    return result
