"""AP Ethernet reachability evaluation from WirelessSnmpDetails-AP journal entries."""

from typing import Any, Dict, Optional

WIRELESS_SNMP_AP_COMMAND = "WirelessSnmpDetails-AP"

WORK_NOTE_OPTIMAL = "Ethernet is up and optimal"
WORK_NOTE_UP_NOT_OPTIMAL = "Ethernet is up but not optimal (speed/duplex mismatch)"
WORK_NOTE_DOWN = "Ethernet link is down"


def _normalize_speed(speed: Optional[str]) -> str:
    if not speed:
        return ""
    return speed.strip().lower().replace(" ", "")


def _normalize_duplex(duplex: Optional[str]) -> str:
    if not duplex:
        return ""
    normalized = duplex.strip().lower().replace(" ", "").replace("-", "")
    if normalized in ("fullduplex", "full"):
        return "full"
    if normalized in ("halfduplex", "half"):
        return "half"
    return normalized


def _is_optimal_speed_and_duplex(speed: Optional[str], duplex: Optional[str]) -> bool:
    """Return True when link is 100 Mbps full duplex."""
    speed_norm = _normalize_speed(speed)
    duplex_norm = _normalize_duplex(duplex)
    return speed_norm in ("100mbps", "100mb/s") and duplex_norm == "full"


def evaluate_ap_ethernet_reachability(
    ethernet_status: Optional[str],
    speed: Optional[str],
    duplex: Optional[str],
) -> Dict[str, str]:
    """
    Evaluate AP Ethernet status against the reachability matrix.

    Returns dict with ``evaluation`` and ``work_note`` keys.
    """
    status_norm = (ethernet_status or "").strip().lower()

    if status_norm == "up":
        if _is_optimal_speed_and_duplex(speed, duplex):
            return {"evaluation": "optimal", "work_note": WORK_NOTE_OPTIMAL}
        return {"evaluation": "up_not_optimal", "work_note": WORK_NOTE_UP_NOT_OPTIMAL}

    if status_norm == "down":
        return {"evaluation": "down", "work_note": WORK_NOTE_DOWN}

    status_display = ethernet_status if ethernet_status is not None else "unknown"
    speed_display = speed if speed is not None else "unknown"
    duplex_display = duplex if duplex is not None else "unknown"
    work_note = (
        f"AP ethernet degraded: status={status_display} "
        f"speed={speed_display} duplex={duplex_display}"
    )
    return {"evaluation": "degraded", "work_note": work_note}


def _extract_ethernet_variables(entry: Dict[str, Any]) -> Dict[str, Optional[str]]:
    variables = entry.get("variables") or {}
    return {
        "ethernet_status": variables.get("ethernet_status"),
        "speed": variables.get("speed"),
        "duplex": variables.get("duplex"),
    }


def build_ap_reachability_from_journal_result(
    case_number: str,
    journal_result: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Build mcp_ap_reachability response from a get_journal_entries-style payload.
    """
    command = journal_result.get("command", WIRELESS_SNMP_AP_COMMAND)
    journal_status = journal_result.get("status", "error")

    base: Dict[str, Any] = {
        "case_number": case_number,
        "command": command,
        "journal_status": journal_status,
    }

    if journal_status != "success":
        return {
            **base,
            "status": journal_status,
            "ethernet_status": None,
            "speed": None,
            "duplex": None,
            "evaluation": None,
            "work_note": None,
            "message": journal_result.get("message") or journal_result.get("error"),
            "entry": None,
        }

    entries = journal_result.get("entries") or []
    if not entries:
        return {
            **base,
            "status": "no_match",
            "ethernet_status": None,
            "speed": None,
            "duplex": None,
            "evaluation": None,
            "work_note": None,
            "message": "No WirelessSnmpDetails-AP journal entry found.",
            "entry": None,
        }

    entry = entries[0]
    ethernet_vars = _extract_ethernet_variables(entry)
    evaluation = evaluate_ap_ethernet_reachability(
        ethernet_vars["ethernet_status"],
        ethernet_vars["speed"],
        ethernet_vars["duplex"],
    )

    return {
        **base,
        "status": "success",
        "ethernet_status": ethernet_vars["ethernet_status"],
        "speed": ethernet_vars["speed"],
        "duplex": ethernet_vars["duplex"],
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
