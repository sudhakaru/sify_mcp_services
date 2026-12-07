#!/usr/bin/env python3
"""
MCP Streamable HTTP Layer ? sify-mcp-services
===============================================
This module adds true MCP protocol support (Streamable HTTP transport, 2025-11-25 spec)
on top of the existing FastAPI REST server.

It does NOT modify or replace any existing REST endpoints.
It mounts a single new route:  POST /mcp

MCP clients (Claude Desktop, Claude.ai, etc.) connect via:
    http://<host>/sify-mcp-services/mcp

All tool implementations delegate directly to the same shared logic
functions already used by the REST API handlers, so there is zero
duplication of business logic.

Architecture:
    FastAPI app (mcp_server.py)
        ??? /extract                    ? existing REST
        ??? /getJournalEntries          ? existing REST
        ??? /getJournalEntries/stream   ? existing SSE (legacy)
        ??? /cases/update               ? existing REST
        ??? /tickets/*                  ? existing REST
        ??? /schemas/*                  ? existing REST
        ??? /mcp                        ? NEW: MCP Streamable HTTP  ?
"""

import asyncio
import json
import logging
from pathlib import Path
from typing import Optional, Any, Dict

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from mcp.server.transport_security import TransportSecuritySettings

try:
    from flt_templates import build_update_case_payload
    from ap_reachability import (
        WIRELESS_SNMP_AP_COMMAND,
        build_ap_reachability_from_journal_result,
    )
    from su_reachability import (
        WIRELESS_SNMP_SU_COMMAND,
        DEFAULT_BUFFER_MINUTES,
        build_su_reachability_from_journal_result,
        execute_su_reachability,
    )
except ImportError:
    from com.sify.flt_templates import build_update_case_payload
    from com.sify.ap_reachability import (
        WIRELESS_SNMP_AP_COMMAND,
        build_ap_reachability_from_journal_result,
    )
    from com.sify.su_reachability import (
        WIRELESS_SNMP_SU_COMMAND,
        DEFAULT_BUFFER_MINUTES,
        build_su_reachability_from_journal_result,
        execute_su_reachability,
    )

logger = logging.getLogger(__name__)
PACKAGED_FLT_TEMPLATE_FILE = Path(__file__).parent / "templates" / "flt_template.json"
MOUNTED_FLT_TEMPLATE_FILE = Path("/app/templates/flt_template.json")
DEFAULT_FLT_TEMPLATE = {
    "template_name": "Template_before_BTL_with_customer",
    "content": (
        "Dear Valued Customer,\n"
        "Greeting from Sify.\n"
        "We have completed First Level Troubleshooting (FLT) within the Sify network, "
        "and all network devices on our side are reachable and functioning normally.\n"
        "However, the Sify device deployed at your branch is currently not reachable. "
        "To expedite resolution, we have initiated customer site Troubleshooting with "
        "your site contact {{contact number}}.\n"
        "Our team is actively working on this issue and taking all necessary steps to "
        "restore connectivity at the earliest possible time.\n"
        "We will keep you updated on further progress.\n"
        "We sincerely regret the inconvenience caused and appreciate your patience.\n"
        "Regards\n"
        "Operations Team\n"
        "SIFY Digital Services Ltd."
    ),
}


def _find_flt_template_content(candidate: Any) -> Optional[str]:
    """Recursively extract likely FLT template text from loose JSON shapes."""
    if isinstance(candidate, str):
        stripped = candidate.strip()
        if not stripped:
            return None
        if "{{contact number}}" in stripped or "\n" in stripped or len(stripped) > 80:
            return candidate
        return None

    if isinstance(candidate, dict):
        preferred_keys = (
            "template_content",
            "content",
            "template",
            "text",
            "body",
            "message",
            "value",
            "work_notes",
        )
        for key in preferred_keys:
            if key in candidate:
                found = _find_flt_template_content(candidate.get(key))
                if found:
                    return found

        for key, value in candidate.items():
            if key in {"template_name", "name", "id", "type"}:
                continue
            found = _find_flt_template_content(value)
            if found:
                return found
        return None

    if isinstance(candidate, list):
        for item in candidate:
            found = _find_flt_template_content(item)
            if found:
                return found

    return None


def _normalize_flt_template_data(template_data: Any) -> Dict[str, Any]:
    """Normalize loose FLT template JSON into a dictionary."""
    if isinstance(template_data, str):
        stripped = template_data.strip()
        if stripped.startswith("{") or stripped.startswith("["):
            template_data = json.loads(stripped)
        else:
            template_data = {"template_name": "flt_template", "content": template_data}

    if isinstance(template_data, list):
        if not template_data:
            raise ValueError("FLT template file must not be an empty array")
        first_item = template_data[0]
        if isinstance(first_item, dict):
            template_data = first_item
        elif isinstance(first_item, str):
            template_data = {"template_name": "flt_template", "content": first_item}
        else:
            raise ValueError("FLT template array must contain an object or string template")

    if not isinstance(template_data, dict):
        raise ValueError("FLT template file must contain a JSON object, string, or single-item array")

    return template_data


def create_mcp_server(
    extractor,
    servicenow_client,
    # Import shared logic functions from mcp_server at call time
    # to avoid circular imports
    simplify_template_result_fn,
    extract_unmatched_commands_fn,
    match_command_to_entry_fn,
    clean_command_fn,
    extract_success_rate_fn,
    extract_command_parameters_fn,
    detect_failure_status_fn,
    extract_wireless_snmp_details_fn,
    parse_timestamp_fn,
    update_case_flt_work_notes_fn=None,
) -> FastMCP:
    """
    Build and return the FastMCP instance with all tools registered.

    Called once during FastAPI startup. Receives shared objects and
    logic functions injected from mcp_server.py ? no globals, no coupling.

    Parameters
    ----------
    extractor : TicketTemplateExtractor
        Loaded template extractor (already initialised).
    servicenow_client : ServiceNowClient
        Authenticated ServiceNow client (may be None if not configured).
    *_fn : callables
        Shared helper functions from mcp_server.py, passed in so this
        module stays decoupled from the main server file.

    Returns
    -------
    FastMCP
        Ready-to-use FastMCP server. Mount its .streamable_http_app()
        onto the FastAPI app at prefix /mcp.
    """

    # Configure transport security to allow all hosts (for Kubernetes/ingress)
    # This disables DNS rebinding protection which causes 421 errors behind proxies
    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=False  # Disable for proxy/ingress environments
    )
    
    mcp = FastMCP(
        name="sify-mcp-services",
        instructions=(
            "MCP server for extracting and analysing templates from "
            "ServiceNow ticket journal entries. "
            "Use extract_templates to analyse a full ticket, or "
            "get_journal_entries to fetch the latest entry for a specific command. "
            "Use mcp_ap_reachability to evaluate AP Ethernet link status from WirelessSnmpDetails-AP. "
            "Use su_reachability to evaluate SU Ethernet status and uptime from WirelessSnmpDetails-SU and compare uptime against a configurable buffer (default 15 minutes). "
            "Use list_tickets to discover available tickets, "
            "get_ticket_info for ticket metadata, and "
            "update_case to add comments to a ticket. "
            "Use update_case_flt_work_notes to render the FLT template and update work notes. "
            "Use populate_and_update_ticket to render a work-note template and update a ServiceNow task."
        ),
        transport_security=transport_security,  # Disable Host header validation
    )

    # ------------------------------------------------------------------ #
    #  Helper: guard against uninitialised extractor / client              #
    # ------------------------------------------------------------------ #

    def _require_extractor():
        if extractor is None:
            raise RuntimeError(
                "Template extractor is not initialised. "
                "Check TEMPLATES_FILE_PATH and server startup logs."
            )

    def _require_servicenow():
        if servicenow_client is None:
            raise RuntimeError(
                "ServiceNow client is not available. "
                "Set SERVICENOW_URL, SERVICENOW_USERNAME, SERVICENOW_PASSWORD."
            )

    async def _update_case_flt_work_notes(sysid: str, contact_number: str) -> dict:
        _require_servicenow()

        if update_case_flt_work_notes_fn is not None:
            return await update_case_flt_work_notes_fn(sysid, contact_number)

        if not sysid or not sysid.strip():
            raise ValueError("sysid is required")
        if not contact_number or not contact_number.strip():
            raise ValueError("contact_number is required")

        candidate_paths = []
        for candidate in (PACKAGED_FLT_TEMPLATE_FILE, MOUNTED_FLT_TEMPLATE_FILE):
            if candidate not in candidate_paths:
                candidate_paths.append(candidate)

        work_notes = None
        for template_path in candidate_paths:
            if not template_path.exists():
                continue

            try:
                with template_path.open("r", encoding="utf-8") as template_file:
                    template_data = json.load(template_file)

                template_data = _normalize_flt_template_data(template_data)
                content = template_data.get("content")
                if not isinstance(content, str) or not content.strip():
                    logger.warning(
                        "FLT template missing direct content string in MCP fallback path; attempting extraction from keys=%s",
                        sorted(template_data.keys()),
                    )
                    content = _find_flt_template_content(template_data)

                if not isinstance(content, str) or not content.strip():
                    raise ValueError("FLT template file must contain a non-empty content-like string")

                work_notes = content.replace("{{contact number}}", contact_number.strip())
                break
            except Exception as exc:
                logger.warning(
                    "Failed to use FLT template candidate in MCP path: path=%s error=%s",
                    template_path,
                    str(exc),
                )

        if work_notes is None:
            logger.warning("Falling back to built-in FLT template content in MCP path")
            work_notes = DEFAULT_FLT_TEMPLATE["content"].replace(
                "{{contact number}}",
                contact_number.strip(),
            )

        response_data = await asyncio.to_thread(
            servicenow_client.update_case_work_notes,
            sysid.strip(),
            work_notes,
        )
        if isinstance(response_data, dict) and "result" in response_data:
            return response_data
        return {"result": response_data}

    # ------------------------------------------------------------------ #
    #  TOOL 1 ? extract_templates                                          #
    # ------------------------------------------------------------------ #

    @mcp.tool(
        name="extract_templates",
        title="Template Extractor",
        description=(
            "Extract command templates and patterns from a ServiceNow ticket's "
            "journal entries. Analyses network troubleshooting commands, extracts "
            "device information, command parameters, success rates, and failure status. "
            "Returns structured data with template matches, variables, and metadata. "
            "Only returns entries that matched a known template (template_id is never null)."
        ),
        annotations=ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
        ),
    )
    async def extract_templates(
        ticket_number: str,
        use_servicenow: bool = True,
    ) -> dict:
        """
        Extract all command templates for a ticket.

        Parameters
        ----------
        ticket_number : str
            ServiceNow case number, e.g. CS4539394M
        use_servicenow : bool
            Fetch live data from ServiceNow (default True).

        Returns
        -------
        dict
            {
              "Case_Number": str,
              "status": "success" | "not_found" | "error",
              "total_commands": int,
              "commands": [ { command, template_id, pattern, variables,
                              parameters, success_rate, failure_status,
                              element, sys_created_on, sys_created_by, value } ]
            }
        """
        _require_extractor()

        use_sn = use_servicenow and servicenow_client is not None

        try:
            if use_sn:
                _require_servicenow()
                result = extractor.extract_templates_json(
                    ticket_number,
                    use_csv=False,
                    use_servicenow=True,
                    servicenow_client=servicenow_client,
                )
            else:
                result = extractor.extract_templates_json(ticket_number)
        except Exception as exc:
            logger.error("extract_templates failed for %s: %s", ticket_number, exc)
            return {
                "Case_Number": ticket_number,
                "status": "error",
                "total_commands": 0,
                "commands": [],
                "error": str(exc),
            }

        if not result:
            return {
                "Case_Number": ticket_number,
                "status": "not_found",
                "total_commands": 0,
                "commands": [],
                "error": f"Ticket {ticket_number} not found or has no journal entries.",
            }

        # Simplify using shared helper
        simplified = simplify_template_result_fn(result)

        # Pick up unmatched WirelessSnmpDetails entries (same logic as REST)
        if use_sn and servicenow_client:
            try:
                journal_entries = servicenow_client.get_ticket_journal_entries(ticket_number)
                unmatched = extract_unmatched_commands_fn(
                    journal_entries, simplified.get("commands", [])
                )
                for u in unmatched:
                    u_cmd = u.get("command", "")
                    duplicate = any(
                        c.get("template_id")
                        and "WirelessSnmpDetails" in u_cmd
                        and "WirelessSnmpDetails" in c.get("command", "")
                        and (
                            ("-AP" in u_cmd and "-AP" in c.get("command", ""))
                            or ("-SU" in u_cmd and "-SU" in c.get("command", ""))
                        )
                        for c in simplified.get("commands", [])
                    )
                    if not duplicate:
                        simplified["commands"].append(u)
            except Exception as exc:
                logger.warning("Could not fetch unmatched commands: %s", exc)

        # Keep only template-matched commands
        simplified["commands"] = [
            c for c in simplified.get("commands", []) if c.get("template_id")
        ]

        # Deduplicate by value field
        seen, deduped = set(), []
        for cmd in simplified["commands"]:
            val = cmd.get("value", "")
            key = val if val else str(
                (cmd.get("command"), cmd.get("template_id"),
                 cmd.get("sys_created_on"), cmd.get("sys_created_by"))
            )
            if key not in seen:
                seen.add(key)
                deduped.append(cmd)
        simplified["commands"] = deduped
        simplified["status"] = "success"
        simplified["total_commands"] = len(deduped)

        return simplified

    # ------------------------------------------------------------------ #
    #  TOOL 2 ? get_journal_entries                                        #
    # ------------------------------------------------------------------ #

    @mcp.tool(
        name="get_journal_entries",
        title="Get Journal Entries",
        description=(
            "Get the latest journal entry for a specific case filtered by command type. "
            "Fetches all journal entries for the case from ServiceNow, filters them by "
            "the requested command (e.g. 'ping vrf', 'WirelessSnmpDetails-AP', "
            "'show ip route'), matches to a template, and returns only the most recent "
            "matching entry (by sys_created_on timestamp). "
            "Returns empty entries list with status='no_match' if no entry matches."
        ),
        annotations=ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
        ),
    )
    async def get_journal_entries(
        case_number: str,
        command: str,
        use_servicenow: bool = True,
    ) -> dict:
        """
        Get the latest journal entry matching a command for a case.

        Parameters
        ----------
        case_number : str
            ServiceNow case number, e.g. CS4539394M
        command : str
            Command filter. Examples: 'ping vrf', 'WirelessSnmpDetails-AP',
            'WirelessSnmpDetails-SU', 'show ip route', 'ap_status via SNMP'
        use_servicenow : bool
            Fetch live data from ServiceNow (default True).

        Returns
        -------
        dict
            {
              "Case_Number": str,
              "command": str,
              "status": "success" | "no_match" | "not_found" | "error",
              "entries_count": int,   # always 0 or 1
              "entries": [ { command, template_id, pattern, variables,
                             parameters, success_rate, failure_status,
                             element, sys_created_on, sys_created_by, value } ]
            }
        """
        _require_extractor()

        if not (use_servicenow and servicenow_client):
            raise RuntimeError(
                "This tool requires ServiceNow. "
                "Set use_servicenow=true and configure ServiceNow credentials."
            )
        _require_servicenow()

        try:
            journal_entries = servicenow_client.get_ticket_journal_entries(case_number)
        except Exception as exc:
            logger.error("Failed to fetch journal entries for %s: %s", case_number, exc)
            return {
                "Case_Number": case_number,
                "command": command,
                "status": "error",
                "entries_count": 0,
                "entries": [],
                "error": str(exc),
            }

        if not journal_entries:
            return {
                "Case_Number": case_number,
                "command": command,
                "status": "not_found",
                "entries_count": 0,
                "entries": [],
            }

        # Filter entries matching the requested command
        matching = [
            e for e in journal_entries
            if match_command_to_entry_fn(command, e.get("text", "") or e.get("value", ""))
        ]

        if not matching:
            return {
                "Case_Number": case_number,
                "command": command,
                "status": "no_match",
                "message": f"No journal entries found matching command '{command}'",
                "entries_count": 0,
                "entries": [],
            }

        # Process each matching entry through template extraction
        results = []
        for entry in matching:
            entry_text = entry.get("text", "") or entry.get("value", "")
            if not entry_text.strip():
                continue

            match = extractor.encoder.match_entry_to_template(entry_text)
            if not match:
                normalized = extractor._normalize_entry_text(entry_text)
                match = extractor.encoder.match_entry_to_template(normalized)

            result_entry = {
                "command": clean_command_fn(entry_text),
                "template_id": match["template_id"] if match else None,
                "pattern": match["template_pattern"] if match else None,
                "Case_Number": case_number,
                "element": entry.get("field", entry.get("element", "work_notes")),
                "sys_created_on": entry.get("created_on", entry.get("sys_created_on", "")),
                "sys_created_by": entry.get("created_by", entry.get("sys_created_by", "")),
                "value": entry_text,
                "variables": match["extracted_variables"] if match else {},
                "parameters": extract_command_parameters_fn(entry_text, entry_text),
            }

            success_rate = extract_success_rate_fn(entry_text)
            if success_rate:
                result_entry["success_rate"] = success_rate

            failure_info = detect_failure_status_fn(entry_text, success_rate, entry_text)
            if failure_info["status"] != "unknown":
                result_entry["failure_status"] = {
                    "status": failure_info["status"],
                    "failure_reason": failure_info.get("failure_reason"),
                    "error_messages": failure_info.get("error_messages", []),
                }

            if "WirelessSnmpDetails" in entry_text:
                wireless = extract_wireless_snmp_details_fn(entry_text)
                if wireless:
                    result_entry["variables"].update(wireless)
                    result_entry["parameters"]["wireless_snmp_details"] = wireless

            if result_entry.get("template_id"):
                results.append(result_entry)

        if not results:
            return {
                "Case_Number": case_number,
                "command": command,
                "status": "no_match",
                "message": "Entries found but none matched a known template.",
                "entries_count": 0,
                "entries": [],
            }

        # Return only the latest entry (sort by sys_created_on descending)
        results.sort(
            key=lambda x: parse_timestamp_fn(x.get("sys_created_on", "")),
            reverse=True,
        )
        latest = [results[0]]

        return {
            "Case_Number": case_number,
            "command": command,
            "status": "success",
            "entries_count": len(latest),
            "entries": latest,
        }

    # ------------------------------------------------------------------ #
    #  TOOL 2b — mcp_ap_reachability                                       #
    # ------------------------------------------------------------------ #

    @mcp.tool(
        name="mcp_ap_reachability",
        title="AP Reachability",
        description=(
            "Check AP Ethernet link status from the latest WirelessSnmpDetails-AP "
            "journal entry for a case. Reads ethernet_status, speed, and duplex "
            "from entry variables and returns a recommended work note."
        ),
        annotations=ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
        ),
    )
    async def mcp_ap_reachability(
        case_number: str,
        use_servicenow: bool = True,
    ) -> dict:
        """
        Evaluate AP Ethernet reachability for a case.

        Parameters
        ----------
        case_number : str
            ServiceNow case number, e.g. CS4539394M
        use_servicenow : bool
            Fetch live data from ServiceNow (default True).

        Returns
        -------
        dict
            {
              "case_number": str,
              "command": "WirelessSnmpDetails-AP",
              "status": "success" | "no_match" | "not_found" | "error",
              "ethernet_status": str | None,
              "speed": str | None,
              "duplex": str | None,
              "evaluation": "optimal" | "up_not_optimal" | "down" | "degraded" | None,
              "work_note": str | None
            }
        """
        journal_result = await get_journal_entries(
            case_number,
            WIRELESS_SNMP_AP_COMMAND,
            use_servicenow=use_servicenow,
        )
        return build_ap_reachability_from_journal_result(case_number, journal_result)

    # ------------------------------------------------------------------ #
    #  TOOL 2c — su_reachability                                           #
    # ------------------------------------------------------------------ #

    @mcp.tool(
        name="su_reachability",
        title="SU Reachability",
        description=(
            "Check SU reachability from the latest WirelessSnmpDetails-SU journal "
            "entry for a case. Reads ethernet_status, speed, duplex, and uptime from entry variables, "
            "compares uptime against current time minus buffer_minutes (default 15), "
            "and returns a recommended work note."
        ),
        annotations=ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
        ),
    )
    async def su_reachability(
        case_number: str,
        use_servicenow: bool = True,
        buffer_minutes: int = DEFAULT_BUFFER_MINUTES,
    ) -> dict:
        """
        Evaluate SU reachability for a case.

        Parameters
        ----------
        case_number : str
            ServiceNow case number, e.g. CS4539394M
        use_servicenow : bool
            Fetch live data from ServiceNow (default True).
        buffer_minutes : int
            Uptime comparison buffer in minutes (default 15).

        Returns
        -------
        dict
            {
              "case_number": str,
              "command": "WirelessSnmpDetails-SU",
              "status": "success" | "unreachable",
              "reachable": bool,
              "ethernet_status": str | None,
              "speed": str | None,
              "duplex": str | None,
              "uptime": str | None,
              "evaluation": "up" | "down" | "unknown" | "unreachable",
              "work_note": str,
              "uptime_less_than_case_age": bool | None,
              "case_age_seconds": int | None,
              "comparison": dict | None
            }
        """
        return await execute_su_reachability(
            case_number,
            get_journal_entries,
            use_servicenow=use_servicenow,
            buffer_minutes=buffer_minutes,
        )

    # ------------------------------------------------------------------ #
    #  TOOL 3 ? list_tickets                                               #
    # ------------------------------------------------------------------ #

    @mcp.tool(
        name="list_tickets",
        title="List Tickets",
        description=(
            "List available tickets from ServiceNow. "
            "Returns a paginated list of tickets with number, sys_id, and state. "
            "Use the query parameter to filter by ServiceNow query syntax "
            "(e.g. 'state=6' for resolved tickets)."
        ),
        annotations=ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
        ),
    )
    async def list_tickets(
        limit: int = 10,
        query: Optional[str] = None,
    ) -> dict:
        """
        List tickets from ServiceNow.

        Parameters
        ----------
        limit : int
            Maximum tickets to return (1-100, default 10).
        query : str, optional
            ServiceNow query string, e.g. 'state=6^ORstate=7'.

        Returns
        -------
        dict
            { "tickets": [ {number, sys_id, state, ...} ], "count": int }
        """
        _require_servicenow()

        limit = max(1, min(100, limit))
        tickets = servicenow_client.get_ticket_numbers(query=query, limit=limit)
        return {"tickets": tickets, "count": len(tickets)}

    # ------------------------------------------------------------------ #
    #  TOOL 4 ? get_ticket_info                                            #
    # ------------------------------------------------------------------ #

    @mcp.tool(
        name="get_ticket_info",
        title="Get Ticket Info",
        description=(
            "Get detailed information about a specific ServiceNow ticket "
            "including number, sys_id, state, and short_description."
        ),
        annotations=ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
        ),
    )
    async def get_ticket_info(ticket_number: str) -> dict:
        """
        Get metadata for a specific ticket.

        Parameters
        ----------
        ticket_number : str
            ServiceNow case number, e.g. CS4539394M

        Returns
        -------
        dict
            { number, sys_id, state, short_description, ... }
        """
        _require_servicenow()

        sys_id = servicenow_client.get_case_sys_id(ticket_number)
        if not sys_id:
            return {
                "number": ticket_number,
                "sys_id": None,
                "state": None,
                "error": f"Ticket {ticket_number} not found.",
            }

        tickets = servicenow_client.get_ticket_numbers(
            query=f"number={ticket_number}",
            limit=1,
            fields=["number", "sys_id", "state", "category",
                    "sys_created_on", "short_description"],
        )
        if tickets:
            return tickets[0]
        return {"number": ticket_number, "sys_id": sys_id}

    # ------------------------------------------------------------------ #
    #  TOOL 5 ? get_raw_journal_entries                                    #
    # ------------------------------------------------------------------ #

    @mcp.tool(
        name="get_raw_journal_entries",
        title="Get Raw Journal Entries",
        description=(
            "Get all raw journal entries for a ticket from ServiceNow "
            "without any template extraction or filtering. "
            "Returns the full list of entries with their original text, "
            "timestamps, and authors. Useful for inspection or debugging."
        ),
        annotations=ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
        ),
    )
    async def get_raw_journal_entries(ticket_number: str) -> dict:
        """
        Get all raw journal entries for a ticket.

        Parameters
        ----------
        ticket_number : str
            ServiceNow case number, e.g. CS4539394M

        Returns
        -------
        dict
            {
              "ticket_number": str,
              "total": int,
              "journal_entries": [ {sys_id, value, sys_created_on, sys_created_by} ]
            }
        """
        _require_servicenow()

        entries = servicenow_client.get_ticket_journal_entries(ticket_number)
        return {
            "ticket_number": ticket_number,
            "total": len(entries),
            "journal_entries": entries,
        }

    # ------------------------------------------------------------------ #
    #  TOOL 6 ? update_case                                                #
    # ------------------------------------------------------------------ #

    @mcp.tool(
        name="mcp_update_case",
        title="Update Case",
        description=(
            "Add a comment or work note to an existing ServiceNow case. "
            "Uses the external integration API to post the comment. "
            "Returns the update status and ServiceNow correlation ID."
        ),
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=False,
            openWorldHint=True,
        ),
    )
    async def update_case(case_number: str, comments: str, state: str | None = None) -> dict:
        """
        Add a comment to a ServiceNow case.

        Parameters
        ----------
        case_number : str
            ServiceNow case number to update, e.g. CS4860159M
        comments : str
            FLT template name; resolved to template_content from flt_template.json.
        state : str, optional
            Case state to set, e.g. IN-PROGRESS.

        Returns
        -------
        dict
            {
              "status": "success" | "unknown",
              "error": bool,
              "correlationid": str | None,
              "number": str | None,
              "sys_id": str | None,
              "message": str | None
            }
        """
        import os, base64, httpx

        servicenow_base_url = os.getenv("SERVICENOW_URL", "")
        update_case_api_url = os.getenv("UPDATE_CASE_API_URL", "")

        if update_case_api_url:
            api_url = update_case_api_url
        elif servicenow_base_url:
            api_url = (
                f"{servicenow_base_url.rstrip('/')}/"
                "api/x_sitl_telco_sify/sifyexternalticketintegrationservices/updateCase"
            )
        else:
            raise RuntimeError(
                "Either SERVICENOW_URL or UPDATE_CASE_API_URL environment variable is required."
            )

        username = os.getenv("UPDATE_CASE_USERNAME")
        password = os.getenv("UPDATE_CASE_PASSWORD")

        if not username or not password:
            raise RuntimeError(
                "UPDATE_CASE_USERNAME and UPDATE_CASE_PASSWORD environment variables are required."
            )

        payload = build_update_case_payload(case_number, comments, state)
        if len(payload["comments"]) > 4000:
            raise ValueError("Resolved comments must not exceed 4000 characters.")

        encoded = base64.b64encode(f"{username}:{password}".encode()).decode()
        headers = {
            "Authorization": f"Basic {encoded}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                api_url,
                json=payload,
                headers=headers,
            )
            resp.raise_for_status()

        data = resp.json()
        result_data = data.get("result", data)
        return {
            "status": result_data.get("status", "unknown"),
            "error": result_data.get("error", True),
            "correlationid": result_data.get("correlationid"),
            "number": result_data.get("number"),
            "sys_id": result_data.get("sys_id"),
            "message": result_data.get("message"),
        }

    @mcp.tool(
        name="update_case_flt_work_notes",
        title="Update Case FLT Work Notes",
        description=(
            "Render the FLT work-notes template with a contact number and "
            "update the ServiceNow case identified by sysid."
        ),
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=False,
            openWorldHint=True,
        ),
    )
    async def update_case_flt_work_notes(sysid: str, contact_number: str) -> dict:
        """
        Update ServiceNow work notes from the FLT template.

        Parameters
        ----------
        sysid : str
            ServiceNow case sys_id
        contact_number : str
            Contact number injected into the FLT template
        """
        return await _update_case_flt_work_notes(sysid, contact_number)

    # ------------------------------------------------------------------ #
    #  TOOL 7 ? populate_and_update_ticket                                 #
    # ------------------------------------------------------------------ #

    @mcp.tool(
        name="populate_and_update_ticket",
        title="Populate And Update Ticket",
        description=(
            "Populate a work-note template with ticket details and update a ServiceNow "
            "task record with rendered work_notes and state via the table API. "
            "Requires ticket_state, blocklist_group_name, no_of_indicators_recieved, "
            "and blocking_action_result to be non-null."
        ),
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=False,
            openWorldHint=True,
        ),
    )
    async def populate_and_update_ticket(
        ticket_sys_id: str,
        template_name: str,
        ticket_state: str,
        blocklist_group_name: str,
        no_of_indicators_recieved: str,
        blocking_action_result: str,
        skipped_ips: str = "",
    ) -> dict:
        """
        Populate a template and update a ServiceNow task.

        Parameters
        ----------
        ticket_sys_id : str
            ServiceNow task sys_id
        template_name : str
            Work-note template name (e.g. update_success_worknotes)
        ticket_state : str
            ServiceNow task state value
        blocklist_group_name : str
            Resolved blocklist group name
        no_of_indicators_recieved : str
            Total number of indicators received
        skipped_ips : str
            IPs skipped because address objects already exist
        blocking_action_result : str
            Result of the blocklist update action
        """
        try:
            from worknote_templates import (
                populate_and_update_task,
                get_worknote_servicenow_client,
            )
        except ImportError:
            from com.sify.worknote_templates import (
                populate_and_update_task,
                get_worknote_servicenow_client,
            )

        try:
            client = get_worknote_servicenow_client()
        except ValueError as exc:
            raise RuntimeError(
                "Work-note ServiceNow client is not available. Set "
                "WORKNOTE_SERVICENOW_URL, WORKNOTE_SERVICENOW_USERNAME, and "
                "WORKNOTE_SERVICENOW_PASSWORD."
            ) from exc

        return await asyncio.to_thread(
            populate_and_update_task,
            ticket_sys_id,
            template_name,
            ticket_state,
            blocklist_group_name,
            no_of_indicators_recieved,
            skipped_ips,
            blocking_action_result,
            client,
        )

    # ------------------------------------------------------------------ #

    logger.info("FastMCP server created with %d tools", len(mcp._tool_manager._tools))
    return mcp

