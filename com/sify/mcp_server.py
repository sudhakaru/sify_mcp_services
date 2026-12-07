#!/usr/bin/env python3
"""
MCP Server with SSE support for Ticket Template Extractor

This server exposes ticket extraction functionality via Model Context Protocol (MCP)
with Server-Sent Events (SSE) for streaming responses.

Usage:
    python -m com.sify.mcp_server

    Or with uvicorn:
    uvicorn com.sify.mcp_server:server_app --host 0.0.0.0 --port 8050
    # NOTE: Use server_app, not app, to get MCP /mcp endpoint
"""
import os
import json
import asyncio
import re
import base64
import logging
from pathlib import Path
from typing import Optional, Dict, List, Any
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import StreamingResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field
import uvicorn
import httpx
import time
import traceback
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

# Import based on environment - use direct imports in Docker, package imports locally
try:
    from extract_ticket_templates import TicketTemplateExtractor
    from servicenow_client import ServiceNowClient, ServiceNowAPIError
    from schemas import (
        GetJournalEntriesInput, GetJournalEntriesOutput,
        ExtractTemplatesInput, ExtractTemplatesOutput,
        UpdateCaseFltWorkNotesInput, UpdateCaseFltWorkNotesOutput,
        PopulateAndUpdateInput, PopulateAndUpdateOutput, ListWorknoteTemplatesOutput,
        TEMPLATE_VARIABLE_SCHEMAS, get_template_schema, get_all_template_schemas
    )
except ImportError:
    # Fallback for local development
    from com.sify.extract_ticket_templates import TicketTemplateExtractor
    from com.sify.servicenow_client import ServiceNowClient, ServiceNowAPIError
    from com.sify.schemas import (
        GetJournalEntriesInput, GetJournalEntriesOutput,
        ExtractTemplatesInput, ExtractTemplatesOutput,
        UpdateCaseFltWorkNotesInput, UpdateCaseFltWorkNotesOutput,
        PopulateAndUpdateInput, PopulateAndUpdateOutput, ListWorknoteTemplatesOutput,
        TEMPLATE_VARIABLE_SCHEMAS, get_template_schema, get_all_template_schemas
    )

try:
    from worknote_templates import (
        list_worknote_template_names,
        populate_and_update_task,
        get_worknote_servicenow_client,
    )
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
    from com.sify.worknote_templates import (
        list_worknote_template_names,
        populate_and_update_task,
        get_worknote_servicenow_client,
    )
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

# Default optimized templates path - check /app/templates first (for Docker/Helm),
# then relative to com.sify package folder.
DEFAULT_TEMPLATES_FILE = Path("/app/templates/optimized_templates.json") if Path(
    "/app/templates/optimized_templates.json").exists() else Path(
    __file__).parent / "templates" / "optimized_templates.json"
PACKAGED_FLT_TEMPLATE_FILE = Path(__file__).parent / "templates" / "flt_template.json"
MOUNTED_FLT_TEMPLATE_FILE = Path("/app/templates/flt_template.json")
FLT_TEMPLATE_FILE = PACKAGED_FLT_TEMPLATE_FILE if PACKAGED_FLT_TEMPLATE_FILE.exists() else MOUNTED_FLT_TEMPLATE_FILE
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

app = FastAPI(
    title="Ticket Template Extractor MCP Server",
    description="MCP server for extracting templates from ServiceNow tickets",
    version="1.0.0"
)


# -- MCP Streamable HTTP -- module-level mount ---------------------------------
# app.mount() MUST be called at module level (before uvicorn starts).
# Calling it inside startup_event() is too late -- routes are already frozen.
#
# The MCP tools use lazy globals: extractor and servicenow_client start as None
# and are set by startup_event(). Since MCP tool calls only happen after the
# server is fully started (and startup_event has run), the globals are always
# populated by the time any tool is actually called.
#
# MCP clients connect via:  POST http://<host>:<port>/mcp
# ------------------------------------------------------------------------------


def get_latest_journal_entries_result(
        case_number: str,
        command: str,
        use_servicenow: bool = True,
) -> Dict[str, Any]:
    """
    Fetch and return the latest journal entry matching a command for a case.

    Shared by get_journal_entries, mcp_ap_reachability, and su_reachability MCP tools.
    """
    if not use_servicenow:
        return {
            "Case_Number": case_number,
            "command": command,
            "status": "error",
            "entries_count": 0,
            "entries": [],
            "error": "ServiceNow is required (use_servicenow=true).",
        }
    if extractor is None:
        return {
            "Case_Number": case_number,
            "command": command,
            "status": "error",
            "entries_count": 0,
            "entries": [],
            "error": "Extractor not initialised",
        }
    if servicenow_client is None:
        return {
            "Case_Number": case_number,
            "command": command,
            "status": "error",
            "entries_count": 0,
            "entries": [],
            "error": "ServiceNow not configured",
        }

    try:
        journal_entries = servicenow_client.get_ticket_journal_entries(case_number)
    except Exception as exc:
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

    matching = [
        entry for entry in journal_entries
        if match_command_to_entry(command, entry.get("text", "") or entry.get("value", ""))
    ]
    if not matching:
        return {
            "Case_Number": case_number,
            "command": command,
            "status": "no_match",
            "message": f"No entries matching '{command}'",
            "entries_count": 0,
            "entries": [],
        }

    results = []
    for entry in matching:
        entry_text = entry.get("text", "") or entry.get("value", "")
        if not entry_text.strip():
            continue

        match = extractor.encoder.match_entry_to_template(entry_text)
        if not match:
            match = extractor.encoder.match_entry_to_template(
                extractor._normalize_entry_text(entry_text)
            )

        result_entry = {
            "command": clean_command(entry_text),
            "template_id": match["template_id"] if match else None,
            "pattern": match["template_pattern"] if match else None,
            "Case_Number": case_number,
            "element": entry.get("field", entry.get("element", "work_notes")),
            "sys_created_on": entry.get("created_on", entry.get("sys_created_on", "")),
            "sys_created_by": entry.get("created_by", entry.get("sys_created_by", "")),
            "value": entry_text,
            "variables": match["extracted_variables"] if match else {},
            "parameters": extract_command_parameters(entry_text, entry_text),
        }

        success_rate = extract_success_rate(entry_text)
        if success_rate:
            result_entry["success_rate"] = success_rate

        failure_info = detect_failure_status(entry_text, success_rate, entry_text)
        if failure_info["status"] != "unknown":
            result_entry["failure_status"] = failure_info

        if "WirelessSnmpDetails" in entry_text:
            wireless_details = extract_wireless_snmp_details(entry_text)
            if wireless_details:
                result_entry["variables"].update(wireless_details)
                result_entry["parameters"]["wireless_snmp_details"] = wireless_details

        if result_entry.get("template_id"):
            results.append(result_entry)

    if not results:
        return {
            "Case_Number": case_number,
            "command": command,
            "status": "no_match",
            "message": "No template match found.",
            "entries_count": 0,
            "entries": [],
        }

    results.sort(key=lambda item: _parse_timestamp(item.get("sys_created_on", "")), reverse=True)
    return {
        "Case_Number": case_number,
        "command": command,
        "status": "success",
        "entries_count": 1,
        "entries": [results[0]],
    }


def _build_mcp_app():
    """
    Build the FastMCP instance at module load time.
    Uses lambda wrappers so all helper functions are resolved at call time,
    not at definition time -- this avoids forward-reference issues.
    """
    try:
        from mcp.server.fastmcp import FastMCP
        from mcp.types import ToolAnnotations
        from mcp.server.transport_security import TransportSecuritySettings

        # Configure transport security to allow all hosts (for Kubernetes/ingress)
        # This disables DNS rebinding protection which causes 421 errors behind proxies
        transport_security = TransportSecuritySettings(
            enable_dns_rebinding_protection=False  # Disable for proxy/ingress environments
        )

        _mcp = FastMCP(
            name="sify-mcp-services",
            instructions=(
                "MCP server for extracting and analysing templates from "
                "ServiceNow ticket journal entries. "
                "Use get_journal_entries to fetch the latest entry for a specific command. "
                "Use mcp_ap_reachability to evaluate AP Ethernet link status from WirelessSnmpDetails-AP. "
                "Use su_reachability to evaluate SU Ethernet status and uptime from WirelessSnmpDetails-SU and compare uptime against a configurable buffer (default 15 minutes). "
                "Use mcp_update_case to add FLT template comments to a case via the integration API. "
                "Use update_case_flt_work_notes to update a case with rendered FLT work notes. "
                "Use populate_and_update_ticket to render a work-note template and update a ServiceNow task."
            ),
            transport_security=transport_security,  # Disable Host header validation
        )

        @_mcp.tool(
            name="get_journal_entries",
            title="Get Journal Entries",
            description=(
                    "Get the latest journal entry for a case filtered by command type. "
                    "Returns only the most recent matching entry."
            ),
            annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                        idempotentHint=True, openWorldHint=True),
        )
        async def _tool_get_journal_entries(case_number: str, command: str,
                                            use_servicenow: bool = True) -> dict:
            return get_latest_journal_entries_result(case_number, command, use_servicenow)

        @_mcp.tool(
            name="mcp_ap_reachability",
            title="AP Reachability",
            description=(
                    "Check AP Ethernet link status from the latest WirelessSnmpDetails-AP "
                    "journal entry for a case. Reads ethernet_status, speed, and duplex "
                    "from entry variables and returns a recommended work note."
            ),
            annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                        idempotentHint=True, openWorldHint=True),
        )
        async def _tool_ap_reachability(
                case_number: str,
                use_servicenow: bool = True,
        ) -> dict:
            journal_result = get_latest_journal_entries_result(
                case_number,
                WIRELESS_SNMP_AP_COMMAND,
                use_servicenow=use_servicenow,
            )
            return build_ap_reachability_from_journal_result(case_number, journal_result)

        @_mcp.tool(
            name="su_reachability",
            title="SU Reachability",
            description=(
                    "Check SU reachability from the latest WirelessSnmpDetails-SU journal "
                    "entry for a case. Reads ethernet_status, speed, duplex, and uptime from entry variables, "
                    "compares uptime against current time minus buffer_minutes (default 15), "
                    "and returns a recommended work note."
            ),
            annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                        idempotentHint=True, openWorldHint=True),
        )
        async def _tool_su_reachability(
                case_number: str,
                use_servicenow: bool = True,
                buffer_minutes: int = DEFAULT_BUFFER_MINUTES,
        ) -> dict:
            return await execute_su_reachability(
                case_number,
                get_latest_journal_entries_result,
                use_servicenow=use_servicenow,
                buffer_minutes=buffer_minutes,
            )

        @_mcp.tool(
            name="mcp_update_case",
            title="Update Case",
            description=(
                    "Add a comment to an existing ServiceNow case using an FLT template name. "
                    "The template is resolved from flt_template.json and sent to the "
                    "ServiceNow external integration API."
            ),
            annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                        idempotentHint=False, openWorldHint=True),
        )
        async def _tool_update_case(
                case_number: str,
                comments: str,
                state: str | None = None,
        ) -> dict:
            try:
                return await update_case_with_comments(case_number, comments, state)
            except Exception as exc:
                return {
                    "status": "error",
                    "error": True,
                    "case_number": case_number,
                    "comments": comments,
                    "message": str(exc),
                }

        @_mcp.tool(
            name="update_case_flt_work_notes",
            title="Update Case FLT Work Notes",
            description=(
                    "Render the FLT work-notes template with a contact number and "
                    "update the ServiceNow case identified by sysid."
            ),
            annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                        idempotentHint=False, openWorldHint=True),
        )
        async def _tool_update_case_flt_work_notes(sysid: str, contact_number: str) -> dict:
            try:
                return await update_case_flt_work_notes(sysid, contact_number)
            except Exception as exc:
                return {
                    "status": "error",
                    "sysid": sysid,
                    "contact_number": contact_number,
                    "error": str(exc),
                }

        @_mcp.tool(
            name="populate_and_update_ticket",
            title="Populate And Update Ticket",
            description=(
                    "Populate a work-note template with ticket details and update a ServiceNow "
                    "task record with rendered work_notes and state via the table API. "
                    "Requires ticket_state, blocklist_group_name, no_of_indicators_recieved, "
                    "and blocking_action_result to be non-null."
            ),
            annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                        idempotentHint=False, openWorldHint=True),
        )
        async def _tool_populate_and_update_ticket(
                ticket_sys_id: str,
                template_name: str,
                ticket_state: str,
                blocklist_group_name: str,
                no_of_indicators_recieved: str,
                blocking_action_result: str,
                skipped_ips: str = "",
        ) -> dict:
            try:
                return await populate_and_update_ticket(
                    ticket_sys_id,
                    template_name,
                    ticket_state,
                    blocklist_group_name,
                    no_of_indicators_recieved,
                    blocking_action_result,
                    skipped_ips,
                )
            except Exception as exc:
                return {
                    "success": False,
                    "ticket_sys_id": ticket_sys_id,
                    "template_name": template_name,
                    "error": str(exc),
                }

        print(f"OK MCP Streamable HTTP tools registered ({len(_mcp._tool_manager._tools)} tools)")
        return _mcp

    except Exception as e:
        import traceback as _tb
        print(f"WARN MCP setup failed: {e}\n{_tb.format_exc()}")
        return None


_mcp_instance = _build_mcp_app()


# Build the combined ASGI app:
# MCP Starlette routes sit at top level (handles /mcp directly)
# FastAPI app handles all other routes via a root Mount
# This avoids FastAPI's mount() prefix-stripping which breaks MCP routing
def _build_combined_app():
    if _mcp_instance is None:
        print("WARN MCP not available, running REST-only mode")
        return app
    try:
        from contextlib import asynccontextmanager
        from starlette.applications import Starlette
        from starlette.routing import Mount

        mcp_starlette = _mcp_instance.streamable_http_app()

        # Add TrustedHostMiddleware to MCP Starlette app to allow all hosts
        # This fixes "Invalid Host header" errors when behind Kubernetes ingress
        # NOTE: Must be added FIRST (outermost) to catch requests before FastMCP's validation
        from starlette.middleware.trustedhost import TrustedHostMiddleware
        # Insert at the beginning to ensure it runs first
        mcp_starlette.user_middleware.insert(0, (
            TrustedHostMiddleware,
            {"allowed_hosts": ["*"]}
        ))

        @asynccontextmanager
        async def combined_lifespan(starlette_app):
            # Initialize extractor and ServiceNow client before starting MCP
            global extractor, servicenow_client, worknote_servicenow_client

            # Initialize extractor
            templates_file = str(DEFAULT_TEMPLATES_FILE)
            if os.path.exists(templates_file):
                try:
                    extractor = TicketTemplateExtractor(templates_file=templates_file)
                    extractor.load_templates()
                    print(f"OK Loaded templates from: {templates_file}")
                except Exception as e:
                    print(f"WARN Failed to load extractor: {e}")
                    extractor = None

            # Initialize ServiceNow client if credentials are available
            try:
                servicenow_client = ServiceNowClient()
                print(f"OK ServiceNow client initialized")
            except ValueError as e:
                print(f"WARN ServiceNow client not initialized: {e}")
                servicenow_client = None
            except Exception as e:
                print(f"WARN ServiceNow client error: {e}")
                servicenow_client = None

            try:
                worknote_servicenow_client = get_worknote_servicenow_client()
                print("OK Work-note ServiceNow client initialized")
            except ValueError as e:
                print(f"WARN Work-note ServiceNow client not initialized: {e}")
                worknote_servicenow_client = None
            except Exception as e:
                print(f"WARN Work-note ServiceNow client error: {e}")
                worknote_servicenow_client = None

            # Start MCP session manager lifespan
            async with _mcp_instance.session_manager.run():
                yield

        # Top-level Starlette app:
        # /mcp route comes from mcp_starlette (no prefix stripping)
        # everything else goes to FastAPI
        combined = Starlette(
            routes=list(mcp_starlette.routes) + [Mount("/", app=app)],
            lifespan=combined_lifespan,
        )

        # Disable Host header validation for proxy/ingress environments
        # This allows requests through Kubernetes ingress with modified Host headers
        # The proxy_headers=True in uvicorn will process X-Forwarded-* headers
        from starlette.middleware.trustedhost import TrustedHostMiddleware
        combined.add_middleware(
            TrustedHostMiddleware,
            allowed_hosts=["*"]  # Allow all hosts (proxy handles security)
        )

        print("OK MCP endpoint ready at /mcp  ->  POST http://<host>:<port>/mcp")
        return combined
    except Exception as e:
        import traceback as _tb
        print(f"WARN Could not build combined app: {e}\n{_tb.format_exc()}")
        return app


server_app = _build_combined_app()


class RequestResponseLoggingMiddleware(BaseHTTPMiddleware):
    """Middleware to log all requests and responses"""

    async def dispatch(self, request: Request, call_next):
        # Log request
        start_time = time.time()
        request_body = None
        try:
            request_body = await self._get_request_body(request)
        except Exception as e:
            logging.warning(f"Failed to read request body: {str(e)}")

        logging.debug(f"=== REQUEST ===")
        logging.debug(f"Method: {request.method}")
        logging.debug(f"URL: {request.url}")
        logging.debug(f"Path: {request.url.path}")
        logging.debug(f"Query Params: {dict(request.query_params)}")
        logging.debug(f"Headers: {dict(request.headers)}")
        if request_body:
            logging.debug(f"Request Body: {request_body}")

        # Process request with exception handling
        try:
            response = await call_next(request)
        except Exception as e:
            # Log the exception with full traceback
            logging.error(f"Unhandled exception in request processing: {str(e)}")
            logging.error(f"Exception type: {type(e).__name__}")
            logging.error(f"Traceback:\n{traceback.format_exc()}")

            # Return a proper error response
            error_detail = f"Internal server error: {str(e)}"
            if isinstance(e, HTTPException):
                error_detail = e.detail
                status_code = e.status_code
            elif isinstance(e, StarletteHTTPException):
                error_detail = e.detail
                status_code = e.status_code
            else:
                status_code = 500
                # Don't expose internal error details in production
                error_detail = "An internal server error occurred. Please check the server logs for details."

            return JSONResponse(
                status_code=status_code,
                content={
                    "error": True,
                    "message": error_detail,
                    "error_type": type(e).__name__
                }
            )

        # Calculate processing time
        process_time = time.time() - start_time

        # Log response
        response_body = None
        if isinstance(response, StreamingResponse):
            response_body = "<Streaming Response>"
        else:
            # Read response body for logging
            try:
                body_bytes = b""
                async for chunk in response.body_iterator:
                    body_bytes += chunk

                if body_bytes:
                    try:
                        body_dict = json.loads(body_bytes.decode('utf-8'))
                        response_body = json.dumps(body_dict, indent=2)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        body_str = body_bytes.decode('utf-8', errors='replace')
                        if len(body_str) > 2000:
                            response_body = body_str[:2000] + "... (truncated)"
                        else:
                            response_body = body_str

                # Recreate response since we consumed the body
                from starlette.responses import Response
                response = Response(
                    content=body_bytes,
                    status_code=response.status_code,
                    headers=dict(response.headers),
                    media_type=response.media_type
                )
            except Exception as e:
                logging.debug(f"Error reading response body: {e}")

        logging.debug(f"=== RESPONSE ===")
        logging.debug(f"Status Code: {response.status_code}")
        logging.debug(f"Headers: {dict(response.headers)}")
        if response_body:
            logging.debug(f"Response Body: {response_body}")
        logging.debug(f"Process Time: {process_time:.3f}s")
        logging.debug(f"================\n")

        return response

    async def _get_request_body(self, request: Request) -> Optional[str]:
        """Extract request body if available"""
        try:
            body = await request.body()
            if body:
                # Try to decode as JSON for pretty printing
                try:
                    import json
                    body_dict = json.loads(body.decode('utf-8'))
                    return json.dumps(body_dict, indent=2)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    return body.decode('utf-8', errors='replace')[:1000]  # Limit length
        except Exception:
            pass
        return None


# Add request/response logging middleware (before CORS)
app.add_middleware(RequestResponseLoggingMiddleware)

# Enable CORS for MCP clients
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Request/Response Models
class ExtractRequest(BaseModel):
    ticket_number: str = Field(..., description="ServiceNow ticket number")
    templates_file: Optional[str] = Field(None, description="Path to templates file (or use TEMPLATES_FILE env var)")
    output_file: Optional[str] = Field(None, description="Output file path (optional)")
    use_servicenow: bool = Field(True, description="Use ServiceNow API (default: True)")


class ExtractResponse(BaseModel):
    ticket_id: str
    status: str
    templates_count: int
    instances_count: int
    journal_entries_count: int
    output_file: Optional[str] = None
    error: Optional[str] = None


class TicketListRequest(BaseModel):
    limit: int = Field(10, ge=1, le=100, description="Number of tickets to retrieve")
    query: Optional[str] = Field(None, description="ServiceNow query string")
    status: Optional[str] = Field(None, description="Filter by status (e.g., 'RESOLVED', 'IN-PROGRESS')")


class TicketListResponse(BaseModel):
    tickets: List[Dict]
    count: int


class UpdateCaseRequest(BaseModel):
    caseNumber: str = Field(..., description="Case number (e.g., CS4860159M)")
    comments: str = Field(
        ...,
        description="FLT template name; resolved to template_content from flt_template.json",
    )
    state: Optional[str] = Field(
        None,
        description="Case state to set (e.g., IN-PROGRESS)",
    )


class UpdateCaseResponse(BaseModel):
    status: str
    error: bool
    correlationid: Optional[str] = None
    number: Optional[str] = None
    sys_id: Optional[str] = None
    message: Optional[str] = None


class GetJournalEntriesRequest(BaseModel):
    case_number: str = Field(..., description="Case number (e.g., CS4539394M)")
    command: str = Field(...,
                         description="Command to filter by (e.g., 'ping', 'show ip route', 'WirelessSnmpDetails-AP')")
    use_servicenow: bool = Field(True, description="Use ServiceNow API (default: True)")
    output_file: Optional[str] = Field(None, description="Output file path (optional)")


# Global extractor instance (initialized on startup)
extractor: Optional[TicketTemplateExtractor] = None
servicenow_client: Optional[ServiceNowClient] = None
worknote_servicenow_client: Optional[ServiceNowClient] = None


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
        logging.debug("FLT template is a string; attempting secondary parsing")
        stripped = template_data.strip()
        if stripped.startswith("{") or stripped.startswith("["):
            template_data = json.loads(stripped)
        else:
            template_data = {"template_name": "flt_template", "content": template_data}

    if isinstance(template_data, list):
        logging.debug("FLT template is a list with %d items", len(template_data))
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


def render_flt_work_notes(contact_number: str) -> Dict[str, Any]:
    """
    Load the FLT template and inject the contact number into the content.

    The template file remains unchanged; substitution happens in memory so the
    same template can be reused for every request.
    """
    if not contact_number or not contact_number.strip():
        raise ValueError("contact_number is required")

    candidate_paths = []
    for candidate in (PACKAGED_FLT_TEMPLATE_FILE, MOUNTED_FLT_TEMPLATE_FILE):
        if candidate not in candidate_paths:
            candidate_paths.append(candidate)

    for candidate_path in candidate_paths:
        logging.debug(
            "Rendering FLT work notes from template candidate: path=%s exists=%s contact_number_length=%d",
            candidate_path,
            candidate_path.exists(),
            len(contact_number.strip()),
        )

        if not candidate_path.exists():
            continue

        try:
            with candidate_path.open("r", encoding="utf-8") as template_file:
                template_data = json.load(template_file)

            logging.debug("Loaded FLT template raw JSON type: %s", type(template_data).__name__)
            template_data = _normalize_flt_template_data(template_data)
            logging.debug(
                "FLT template normalized to dict with keys=%s from path=%s",
                sorted(template_data.keys()),
                candidate_path,
            )

            content = template_data.get("content")
            if not isinstance(content, str) or not content.strip():
                logging.warning(
                    "FLT template missing direct content string; attempting fallback extraction from keys=%s",
                    sorted(template_data.keys()),
                )
                content = _find_flt_template_content(template_data)

            if not isinstance(content, str) or not content.strip():
                raise ValueError("FLT template file must contain a non-empty content-like string")

            rendered_template = dict(template_data)
            rendered_template["content"] = content.replace("{{contact number}}", contact_number.strip())
            logging.debug(
                "Rendered FLT template: template_name=%s content_length=%d placeholder_remaining=%s source=%s",
                rendered_template.get("template_name"),
                len(rendered_template["content"]),
                "{{contact number}}" in rendered_template["content"],
                candidate_path,
            )
            return rendered_template
        except Exception as exc:
            logging.warning(
                "Failed to use FLT template candidate: path=%s error=%s",
                candidate_path,
                str(exc),
            )

    logging.warning("Falling back to built-in FLT template content")
    rendered_template = dict(DEFAULT_FLT_TEMPLATE)
    rendered_template["content"] = rendered_template["content"].replace(
        "{{contact number}}",
        contact_number.strip(),
    )
    logging.debug(
        "Rendered built-in FLT template: template_name=%s content_length=%d placeholder_remaining=%s",
        rendered_template.get("template_name"),
        len(rendered_template["content"]),
        "{{contact number}}" in rendered_template["content"],
    )
    return rendered_template


async def update_case_flt_work_notes(sysid: str, contact_number: str) -> Dict[str, Any]:
    """Render the FLT template and PUT it to the ServiceNow case record."""
    if not sysid or not sysid.strip():
        raise ValueError("sysid is required")
    if servicenow_client is None:
        raise RuntimeError(
            "ServiceNow client is not available. Set SERVICENOW_URL, "
            "SERVICENOW_USERNAME, and SERVICENOW_PASSWORD."
        )

    logging.debug(
        "Starting FLT work-notes update: sysid=%s contact_number_length=%d",
        sysid.strip(),
        len(contact_number.strip()) if contact_number else 0,
    )

    rendered_template = render_flt_work_notes(contact_number)
    work_notes = rendered_template["content"]

    logging.debug(
        "Calling ServiceNow PUT for FLT work notes: sysid=%s work_notes_length=%d",
        sysid.strip(),
        len(work_notes),
    )

    response_data = await asyncio.to_thread(
        servicenow_client.update_case_work_notes,
        sysid.strip(),
        work_notes,
    )

    logging.debug(
        "ServiceNow PUT completed for FLT work notes: sysid=%s response_type=%s has_result=%s",
        sysid.strip(),
        type(response_data).__name__,
        isinstance(response_data, dict) and "result" in response_data,
    )

    if isinstance(response_data, dict) and "result" in response_data:
        return response_data
    return {"result": response_data}


async def populate_and_update_ticket(
        ticket_sys_id: str,
        template_name: str,
        ticket_state: str,
        blocklist_group_name: str,
        no_of_indicators_recieved: str,
        blocking_action_result: str,
        skipped_ips: str = "",
) -> Dict[str, Any]:
    """Render a work-note template and PATCH the ServiceNow task record."""
    client = worknote_servicenow_client
    if client is None:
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


async def update_case_with_comments(
        case_number: str,
        comments: str,
        state: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Update a case with comments using the external ServiceNow integration API.

    The comments field is an FLT template_name resolved from flt_template.json.
    """
    try:
        from case_integration import update_case_via_integration
    except ImportError:
        from com.sify.case_integration import update_case_via_integration

    return await update_case_via_integration(case_number, comments, state)


def _parse_timestamp(ts_str: str) -> tuple:
    """
    Parse a ServiceNow timestamp string to a sortable tuple.

    Accepts format: 'MM/DD/YYYY HH:MM:SS AM/PM'
    Returns (year, month, day, hour, minute, second) for sorting.
    Returns (0,0,0,0,0,0) for empty or unparseable input.

    Extracted as a module-level utility so it can be shared between
    the REST handlers and the MCP tool layer, avoiding duplication.
    """
    if not ts_str:
        return (0, 0, 0, 0, 0, 0)
    try:
        parts = ts_str.split()
        date_part = parts[0]  # "08/05/2025"
        time_part = parts[1] if len(parts) > 1 else "00:00:00"
        am_pm = parts[2].upper() if len(parts) > 2 else "AM"

        month, day, year = (int(x) for x in date_part.split("/"))
        hour, minute, second = (int(x) for x in time_part.split(":"))

        if am_pm == "PM" and hour != 12:
            hour += 12
        elif am_pm == "AM" and hour == 12:
            hour = 0

        return (year, month, day, hour, minute, second)
    except (ValueError, IndexError, AttributeError):
        return (0, 0, 0, 0, 0, 0)


def extract_success_rate(text: str) -> Optional[Dict[str, Any]]:
    """
    Extract success rate from command output text

    Looks for patterns like:
    - "Success rate is 0 percent (0/5)"
    - "Success rate is 100 percent (5/5)"

    Returns dict with percent, successful, total, formatted, or None if not found
    """
    if not text:
        return None

    # Pattern: "Success rate is X percent (Y/Z)"
    pattern = r'Success rate is (\d+)\s*percent\s*\((\d+)/(\d+)\)'
    match = re.search(pattern, text, re.IGNORECASE)

    if match:
        percent = int(match.group(1))
        successful = int(match.group(2))
        total = int(match.group(3))
        return {
            "percent": percent,
            "successful": successful,
            "total": total,
            "formatted": f"{percent}% ({successful}/{total})"
        }

    return None


def extract_wireless_snmp_details(text: str) -> Dict[str, Any]:
    """
    Extract parameters from WirelessSnmpDetails commands

    Examples:
    - WirelessSnmpDetails-AP ethernet:Link is up. Speed=100Mbps. Duplex=full...
    - WirelessSnmpDetails-SU ethernet:Link is up. Speed=100Mbps...

    Returns dict with extracted fields:
    - device_type: "AP" or "SU"
    - ethernet_status: "up" or "down"
    - speed: Speed value (e.g., "100Mbps")
    - duplex: Duplex value (e.g., "full", "half")
    - duplex_mode: "Forced" or "Negotiated"
    - cpu_utilization: CPU utilization value
    - memory_utilization: Memory utilization value
    - uptime: Uptime string
    - rssi: RSSI value
    - snr: SNR value
    - number_of_su_association: Number of SU associations
    """
    details = {}

    # Check if this is a WirelessSnmpDetails command
    if "WirelessSnmpDetails" not in text:
        return details

    # Extract device type (AP or SU)
    device_match = re.search(r'WirelessSnmpDetails-([A-Z]+)', text)
    if device_match:
        details["device_type"] = device_match.group(1)

    # Extract ethernet status: "ethernet:Link is up" or "ethernet:Link is down"
    ethernet_match = re.search(r'ethernet:Link is (up|down)', text, re.IGNORECASE)
    if ethernet_match:
        details["ethernet_status"] = ethernet_match.group(1).lower()

    # Extract Speed: "Speed=100Mbps"
    speed_match = re.search(r'Speed=([^\s.]+)', text, re.IGNORECASE)
    if speed_match:
        details["speed"] = speed_match.group(1)

    # Extract Duplex: "Duplex=full" or "Duplex=half"
    duplex_match = re.search(r'Duplex=([^\s.]+)', text, re.IGNORECASE)
    if duplex_match:
        details["duplex"] = duplex_match.group(1)

    # Extract Duplex mode: "Forced" or "Negotiated" (appears after Duplex)
    duplex_mode_match = re.search(r'Duplex=[^\s.]+\.\s*(Forced|Negotiated)', text, re.IGNORECASE)
    if duplex_mode_match:
        details["duplex_mode"] = duplex_mode_match.group(1)

    # Extract CPU utilization: "cpu_utilization:18"
    cpu_match = re.search(r'cpu_utilization:(\d+)', text, re.IGNORECASE)
    if cpu_match:
        details["cpu_utilization"] = int(cpu_match.group(1))

    # Extract Memory utilization: "memory_utilization:29772"
    memory_match = re.search(r'memory_utilization:(\d+)', text, re.IGNORECASE)
    if memory_match:
        details["memory_utilization"] = int(memory_match.group(1))

    # Extract Uptime: "uptime:18 days, 14 hrs, 50 mins, 48 secs"
    # Pattern matches from "uptime:" to "secs" (inclusive)
    uptime_match = re.search(r'uptime:([^n]+(?:days?|hrs?|mins?|secs?)[^.]*)', text, re.IGNORECASE)
    if uptime_match:
        details["uptime"] = uptime_match.group(1).strip()

    # Extract RSSI: "RSSI=-96" or "rssi:-74"
    rssi_match = re.search(r'(?:RSSI|rssi)[:=](-?\d+)', text, re.IGNORECASE)
    if rssi_match:
        details["rssi"] = int(rssi_match.group(1))

    # Extract SNR: "SNR=-1" or "SNR=20" or "snr:20"
    # Handle both formats: "SNR=-1" and "snr:20"
    # Also handle "snr:RSSI=-96, SNR=-1" format - extract the SNR value after comma
    snr_patterns = [
        r'SNR=(-?\d+)',  # "SNR=-1" or "SNR=20"
        r'snr:(-?\d+)',  # "snr:20"
        r',\s*SNR=(-?\d+)',  # ", SNR=-1" (from "RSSI=-96, SNR=-1")
    ]
    for pattern in snr_patterns:
        snr_match = re.search(pattern, text, re.IGNORECASE)
        if snr_match:
            details["snr"] = int(snr_match.group(1))
            break

    # Extract number of SU associations: "number_of_su_association:8"
    # Handle both normal case and error case: "number_of_su_association:NoSuchObject:..."
    su_assoc_match = re.search(r'number_of_su_association:(\d+)', text, re.IGNORECASE)
    if su_assoc_match:
        details["number_of_su_association"] = int(su_assoc_match.group(1))
    else:
        # Check for error case
        nosuch_match = re.search(r'number_of_su_association:NoSuchObject', text, re.IGNORECASE)
        if nosuch_match:
            details["number_of_su_association"] = None
            details["number_of_su_association_error"] = "NoSuchObject"

    return details


def extract_command_parameters(command_text: str, original_text: str = "") -> Dict[str, Any]:
    """
    Extract parameters from command text (IPs, VRFs, interfaces, etc.)

    Returns dict with extracted parameters:
    - ip_addresses: List of IP addresses
    - vrf: VRF name if found
    - interface: Interface name if found
    - command_name: Base command name (ping, show, etc.)
    - wireless_snmp_details: Dict with WirelessSnmpDetails fields (if applicable)
    """
    params = {
        "ip_addresses": [],
        "vrf": None,
        "interface": None,
        "command_name": None,
        "wireless_snmp_details": {}
    }

    if not command_text and not original_text:
        return params

    # Combine both texts for better extraction
    text = (command_text + " " + original_text).strip()

    # Extract IP addresses (IPv4)
    ip_pattern = r'\b(?:\d{1,3}\.){3}\d{1,3}\b'
    ip_matches = re.findall(ip_pattern, text)
    if ip_matches:
        params["ip_addresses"] = list(set(ip_matches))  # Remove duplicates

    # Extract VRF name (patterns like "vrf 1087-BAJAJ-Mesh" or "VRF 1087-BAJAJ-Mesh")
    vrf_pattern = r'vrf\s+([A-Z0-9\-]+)'
    vrf_match = re.search(vrf_pattern, text, re.IGNORECASE)
    if vrf_match:
        params["vrf"] = vrf_match.group(1)

    # Extract interface names (patterns like "Bundle-Ether9.2509431", "GigabitEthernet0/0/1.2123137", etc.)
    interface_patterns = [
        r'(Bundle-Ether\d+\.\d+)',  # Bundle-Ether9.2509431
        r'(GigabitEthernet\d+/\d+/\d+\.\d+)',  # GigabitEthernet0/0/1.2123137
        r'(Ethernet\d+/\d+/\d+\.\d+)',  # Ethernet0/0/1.2123137
        r'(show\s+interface\s+([A-Za-z0-9\-/\.]+))',  # "show interface Bundle-Ether9.2509431"
        r'(interface\s+([A-Za-z0-9\-/\.]+))',  # Generic interface pattern
    ]
    for pattern in interface_patterns:
        interface_match = re.search(pattern, text, re.IGNORECASE)
        if interface_match:
            # Get the interface name from the appropriate group
            if interface_match.lastindex and interface_match.lastindex >= 1:
                params["interface"] = interface_match.group(interface_match.lastindex)
            else:
                params["interface"] = interface_match.group(0)
            break

    # Extract base command name (first meaningful command word like "ping", "show", "sh")
    # Common network commands to look for (in order of preference)
    common_commands = ['ping', 'show', 'sh', 'executed', 'wirelesssnmpdetails']

    # Look for command words in the first 200 characters (to avoid matching in command output)
    text_prefix = text[:200].lower()

    # Find the first occurrence of any common command (as whole words)
    command_found = None
    earliest_pos = len(text_prefix)

    for cmd in common_commands:
        # Match as whole word to avoid partial matches
        pattern = r'\b' + re.escape(cmd) + r'\b'
        match = re.search(pattern, text_prefix, re.IGNORECASE)
        if match:
            pos = match.start()
            if pos < earliest_pos:
                earliest_pos = pos
                command_found = cmd

    if command_found:
        params["command_name"] = command_found
    else:
        # Fallback: use first word (skip common prefixes)
        command_words = text.split()
        if command_words:
            first_word = command_words[0].lower()
            # Skip prefixes like "command", "executed", "wan", "pe"
            skip_words = ['command', 'executed', 'wan', 'pe', 'output', ':', 'to']
            if first_word in skip_words:
                # Find first meaningful word
                for word in command_words[1:10]:
                    word_lower = word.lower().rstrip('.,:;')
                    if word_lower not in skip_words and len(word_lower) > 1:
                        first_word = word_lower
                        break
            params["command_name"] = first_word

    # Extract WirelessSnmpDetails parameters
    wireless_details = extract_wireless_snmp_details(text)
    if wireless_details:
        params["wireless_snmp_details"] = wireless_details

    return params


def detect_failure_status(original_text: str, success_rate: Optional[Dict] = None, command_text: str = "") -> Dict[
    str, Any]:
    """
    Detect failure status from command output

    Returns dict with:
    - status: "success", "failure", "partial", or "unknown"
    - failure_reason: Reason for failure if applicable
    - error_messages: List of error messages found
    """
    failure_info = {
        "status": "unknown",
        "failure_reason": None,
        "error_messages": []
    }

    text = (original_text + " " + command_text).lower()

    # Check success rate
    if success_rate:
        percent = success_rate.get("percent", 0)
        if percent == 0:
            failure_info["status"] = "failure"
            failure_info["failure_reason"] = "0% success rate"
        elif percent < 100:
            failure_info["status"] = "partial"
            failure_info["failure_reason"] = f"{percent}% success rate"
        else:
            failure_info["status"] = "success"
    else:
        # Check for error indicators in text
        error_patterns = [
            (r'incomplete command', 'Incomplete command'),
            (r'% incomplete', 'Incomplete command'),
            (r'unable to parse', 'Unable to parse'),
            (r'unable to', 'Unable to perform operation'),
            (r'error', 'Error detected'),
            (r'failed', 'Operation failed'),
            (r'timeout', 'Timeout occurred'),
            (r'cannot', 'Cannot perform operation'),
            (r'link is down', 'Link is down'),
            (r'line protocol is down', 'Line protocol is down'),
            (r'packet loss', 'Packet loss detected'),
            (r'success rate is 0 percent', '0% success rate'),
        ]

        for pattern_tuple in error_patterns:
            pattern, description = pattern_tuple
            if re.search(pattern, text, re.IGNORECASE):
                failure_info["error_messages"].append(description)
                if failure_info["status"] == "unknown":
                    failure_info["status"] = "failure"
                    failure_info["failure_reason"] = description

        # Check for success indicators
        success_patterns = [
            r'success rate is 100',
            r'link is up',
            r'line protocol is up',
            r'packets: sent = \d+, received = \d+, lost = 0',
        ]

        success_found = False
        for pattern in success_patterns:
            if re.search(pattern, text, re.IGNORECASE):
                success_found = True
                break

        if success_found and failure_info["status"] == "unknown":
            failure_info["status"] = "success"

    return failure_info


def clean_command(command_text: str) -> str:
    """
    Clean up command text to extract just the command

    Removes timestamps, device info, and other noise
    """
    if not command_text:
        return ""

    # Remove common prefixes/suffixes
    # Remove "RP/0/RSP0/CPU0:" and similar device prompts
    command = re.sub(r'RP/\d+/RSP\d+/CPU\d+:', '', command_text)

    # Remove timestamps like "Tue Apr 1 01:06:42.861 IST"
    command = re.sub(r'[A-Z][a-z]{2}\s+[A-Z][a-z]{2}\s+\d+\s+\d{2}:\d{2}:\d{2}\.\d+\s+[A-Z]{3}', '', command)

    # Remove "Connected to X.X.X.X"
    command = re.sub(r'Connected to \d+\.\d+\.\d+\.\d+', '', command)

    # Remove "Type escape sequence to abort"
    command = re.sub(r'Type escape sequence to abort\.', '', command)

    # Remove "Sending X, Y-byte ICMP Echos..." lines
    command = re.sub(r'Sending \d+,\s*\d+-byte ICMP Echos.*?timeout is \d+ seconds:', '', command, flags=re.DOTALL)

    # Remove dots (ping output indicators)
    command = re.sub(r'\.{3,}', '', command)

    # Remove success rate line (we extract it separately)
    command = re.sub(r'Success rate is \d+\s*percent\s*\(\d+/\d+\)', '', command, flags=re.IGNORECASE)

    # Extract command name (first meaningful word/phrase)
    # Look for "Command :" pattern
    cmd_match = re.search(r'Command\s*:\s*([^\n\r:]+)', command, re.IGNORECASE)
    if cmd_match:
        command = cmd_match.group(1).strip()
        # Handle cases like "WirelessSnmpDetails-Failed-SU :" - remove trailing colon and spaces
        if command.endswith(':'):
            command = command[:-1].strip()
    else:
        # Fallback: try to extract from the beginning if no "Command :" pattern
        # For WirelessSnmpDetails commands, extract the full command type
        wireless_match = re.search(r'WirelessSnmpDetails-([A-Za-z-]+)', command, re.IGNORECASE)
        if wireless_match:
            command = f"WirelessSnmpDetails-{wireless_match.group(1)}"

    # Remove "Wan Pe Ping Output" prefix
    command = re.sub(r'^Wan Pe Ping Output\s*', '', command, flags=re.IGNORECASE)

    # Clean up whitespace
    command = ' '.join(command.split())

    # Limit length (but preserve full WirelessSnmpDetails commands)
    if len(command) > 200 and not command.startswith('WirelessSnmpDetails'):
        command = command[:200] + "..."

    return command.strip()


def extract_unmatched_commands(journal_entries: List[Dict], existing_commands: List[Dict]) -> List[Dict]:
    """
    Extract commands from journal entries that don't match any template

    Args:
        journal_entries: List of journal entries from ServiceNow
        existing_commands: List of commands already extracted from templates

    Returns:
        List of command entries for unmatched commands (WirelessSnmpDetails, etc.)
    """
    unmatched = []

    # Create a set of already processed command texts to avoid duplicates
    processed_texts = set()
    for cmd in existing_commands:
        cmd_text = cmd.get("command", "")
        if cmd_text:
            # Normalize for comparison
            processed_texts.add(cmd_text[:200].strip().lower())

    for entry in journal_entries:
        entry_text = entry.get("text", "") or entry.get("value", "")
        if not entry_text:
            continue

        # Check if this entry contains WirelessSnmpDetails
        if "WirelessSnmpDetails" in entry_text:
            # Normalize for duplicate check
            normalized = entry_text[:200].strip().lower()
            if normalized not in processed_texts:
                processed_texts.add(normalized)

                # Extract WirelessSnmpDetails
                wireless_details = extract_wireless_snmp_details(entry_text)
                if wireless_details:
                    # Extract command parameters
                    command_params = extract_command_parameters(entry_text, entry_text)

                    # Create command entry
                    cmd_entry = {
                        "command": clean_command(entry_text) or entry_text[:200],
                        "template_id": None,  # No template match
                        "pattern": None,
                        "variables": wireless_details.copy(),
                        "parameters": {
                            "wireless_snmp_details": wireless_details,
                            "command_name": "wirelesssnmpdetails"
                        }
                    }

                    # Add failure status if applicable
                    failure_info = detect_failure_status(entry_text, None, entry_text)
                    if failure_info["status"] != "unknown":
                        cmd_entry["failure_status"] = {
                            "status": failure_info["status"],
                            "failure_reason": failure_info.get("failure_reason"),
                            "error_messages": failure_info.get("error_messages", [])
                        }

                    unmatched.append(cmd_entry)

        # Also check for other command patterns that might not match templates
        # Like "Wan Pe Ping Output - failure"
        elif "Command :" in entry_text or "Wan Pe" in entry_text:
            normalized = entry_text[:200].strip().lower()
            if normalized not in processed_texts:
                # Check if it's a command that should be extracted
                if any(pattern in entry_text for pattern in ["WirelessSnmpDetails", "Wan Pe Ping", "Wan Pe Service"]):
                    processed_texts.add(normalized)

                    # Extract command parameters
                    command_params = extract_command_parameters(entry_text, entry_text)

                    # Only add if it has meaningful parameters
                    if command_params.get("wireless_snmp_details") or "Wan Pe" in entry_text:
                        cmd_entry = {
                            "command": clean_command(entry_text) or entry_text[:200],
                            "template_id": None,
                            "pattern": None,
                            "variables": {},
                            "parameters": {}
                        }

                        # Add parameters
                        if command_params.get("wireless_snmp_details"):
                            cmd_entry["variables"] = command_params["wireless_snmp_details"].copy()
                            cmd_entry["parameters"]["wireless_snmp_details"] = command_params["wireless_snmp_details"]

                        if command_params.get("ip_addresses"):
                            cmd_entry["parameters"]["ip_addresses"] = command_params["ip_addresses"]
                        if command_params.get("vrf"):
                            cmd_entry["parameters"]["vrf"] = command_params["vrf"]
                        if command_params.get("command_name"):
                            cmd_entry["parameters"]["command_name"] = command_params["command_name"]

                        # Extract success rate
                        success_rate = extract_success_rate(entry_text)
                        if success_rate:
                            cmd_entry["success_rate"] = success_rate

                        # Add failure status
                        failure_info = detect_failure_status(entry_text, success_rate, entry_text)
                        if failure_info["status"] != "unknown" or failure_info.get("failure_reason"):
                            cmd_entry["failure_status"] = {
                                "status": failure_info["status"],
                                "failure_reason": failure_info.get("failure_reason"),
                                "error_messages": failure_info.get("error_messages", [])
                            }

                        unmatched.append(cmd_entry)

    return unmatched


def simplify_template_result(full_result: Dict) -> Dict:
    """
    Simplify template result to include command, success rate, and all template variables

    Returns:
        {
            "ticket_id": "...",
            "commands": [
                {
                    "command": "show ip route...",
                    "template_id": "TMPL_026",
                    "pattern": "Executed {command_type} on device {device}",
                    "variables": {
                        "command_type": "show ip route...",
                        "device": "UP-VAR-VAR-T2-ST-SBE-C1KX-R02"
                    },
                    "success_rate": {
                        "percent": 100,
                        "successful": 5,
                        "total": 5,
                        "formatted": "100% (5/5)"
                    }
                },
                ...
            ]
        }
    """
    simplified = {
        "Case_Number": full_result.get("ticket_id", ""),
        "commands": []
    }

    templates = full_result.get("templates", [])

    for template in templates:
        template_id = template.get("id", "")
        pattern = template.get("pattern", "")

        # Get instances
        instances = template.get("instances", [])
        if not instances and "values" in template:
            # Single instance format
            instances = [template]

        for instance in instances:
            values = instance.get("values", {})
            original_text = instance.get("original_text", "")
            command_type = values.get("command_type", "")

            # Get metadata from instance or extracted_from
            # IMPORTANT: sys_time is passed through exactly as received from ServiceNow - no transformation
            timestamp = instance.get("timestamp") or instance.get("extracted_from", {}).get("timestamp", "")
            author = instance.get("author") or instance.get("extracted_from", {}).get("author", "")
            # Try to get field/category from extracted_from or instance
            field = instance.get("field") or instance.get("extracted_from", {}).get("field", "")
            # If field is empty, try to infer from context (work_notes is default)
            if not field:
                field = "work_notes"  # Default category

            # Extract command
            # For WirelessSnmpDetails commands, extract full command from original_text to preserve full type
            if 'WirelessSnmpDetails' in original_text:
                # Extract full WirelessSnmpDetails command type (e.g., "WirelessSnmpDetails-Failed-SU")
                # Pattern: "Command : WirelessSnmpDetails-Failed-SU :" or "Command : WirelessSnmpDetails-AP"
                wireless_match = re.search(r'Command\s*:\s*WirelessSnmpDetails-([A-Za-z-]+)(?:\s*:)?', original_text,
                                           re.IGNORECASE)
                if wireless_match:
                    command = f"WirelessSnmpDetails-{wireless_match.group(1)}"
                else:
                    # Fallback to clean_command
                    command = clean_command(command_type or original_text)
            else:
                command = clean_command(command_type or original_text)

            # Only include if we have a command or text
            if not command and not original_text:
                continue

            # Extract all template variables (values that fill the {} placeholders)
            variables = {}
            if values:
                # Copy all values from the template instance
                for key, value in values.items():
                    if value:  # Only include non-empty values
                        variables[key] = value

                # Fix command_type for WirelessSnmpDetails commands if it's truncated
                if 'command_type' in variables and 'WirelessSnmpDetails' in original_text:
                    # Extract full WirelessSnmpDetails command type from original_text
                    wireless_match = re.search(r'Command\s*:\s*WirelessSnmpDetails-([A-Za-z-]+)(?:\s*:)?',
                                               original_text, re.IGNORECASE)
                    if wireless_match:
                        full_command_type = f"WirelessSnmpDetails-{wireless_match.group(1)}"
                        # Only update if the current value is truncated (shorter than the full command)
                        if len(variables['command_type']) < len(full_command_type):
                            variables['command_type'] = full_command_type

            # Extract success rate
            success_rate = None
            if original_text:
                success_rate = extract_success_rate(original_text)
            elif command_type:
                success_rate = extract_success_rate(command_type)

            # Extract command parameters (IPs, VRFs, interfaces, etc.)
            command_params = extract_command_parameters(command or command_type, original_text)

            # Add WirelessSnmpDetails fields as individual variables
            wireless_details = command_params.get("wireless_snmp_details", {})
            if wireless_details:
                for key, value in wireless_details.items():
                    if value is not None and value != "":
                        variables[key] = value

            # Detect failure status
            failure_info = detect_failure_status(original_text, success_rate, command or command_type)

            # Get Case_Number from simplified result
            case_number = simplified.get("Case_Number", "")

            cmd_entry = {
                "command": command or original_text,  # Use original text if command is empty
                "template_id": template_id,
                "pattern": pattern,
                "Case_Number": case_number,  # Add Case_Number to each command
                "element": field,  # work_notes or comments (renamed from category)
                "sys_created_on": timestamp,
                # Timestamp - passed through exactly as received from ServiceNow (no transformation) (renamed from sys_time)
                "sys_created_by": author,  # Author/creator (renamed from Done_by)
                "value": original_text  # Full original journal entry text (renamed from original_text)
            }

            # Add variables if we have any
            if variables:
                cmd_entry["variables"] = variables

            # Add command parameters
            if (command_params.get("ip_addresses") or command_params.get("vrf") or
                    command_params.get("interface") or command_params.get("command_name") or
                    command_params.get("wireless_snmp_details")):
                cmd_entry["parameters"] = {}
                if command_params.get("ip_addresses"):
                    cmd_entry["parameters"]["ip_addresses"] = command_params["ip_addresses"]
                if command_params.get("vrf"):
                    cmd_entry["parameters"]["vrf"] = command_params["vrf"]
                if command_params.get("interface"):
                    cmd_entry["parameters"]["interface"] = command_params["interface"]
                if command_params.get("command_name"):
                    cmd_entry["parameters"]["command_name"] = command_params["command_name"]
                if command_params.get("wireless_snmp_details"):
                    cmd_entry["parameters"]["wireless_snmp_details"] = command_params["wireless_snmp_details"]

            # Add success rate if found
            if success_rate:
                cmd_entry["success_rate"] = success_rate

            # Add failure status
            if failure_info["status"] != "unknown" or failure_info.get("failure_reason") or failure_info.get(
                    "error_messages"):
                cmd_entry["failure_status"] = {
                    "status": failure_info["status"],
                    "failure_reason": failure_info.get("failure_reason"),
                    "error_messages": failure_info.get("error_messages", [])
                }

            simplified["commands"].append(cmd_entry)

    return simplified


def match_command_to_entry(command: str, entry_text: str) -> bool:
    """
    Check if a journal entry matches the given command

    Args:
        command: Command to match (e.g., 'ping', 'show ip route', 'WirelessSnmpDetails-AP')
        entry_text: Journal entry text

    Returns:
        True if entry matches the command, False otherwise
    """
    if not command or not entry_text:
        return False

    # Normalize both for comparison
    command_lower = command.lower().strip()
    entry_lower = entry_text.lower()

    # Extract command from entry text
    cleaned_cmd = clean_command(entry_text).lower().strip()

    # For WirelessSnmpDetails commands, require exact device type match
    # Input commands can be: WirelessSnmpDetails AP, ap_status via SNMP, etc.
    # All map to WirelessSnmpDetails-{device_type} format
    if 'wirelesssnmpdetails' in command_lower or 'ap_status' in command_lower or 'su_status' in command_lower or 'lm_status' in command_lower:
        # Extract device type from various input patterns
        requested_device_type = None

        # Pattern 1: WirelessSnmpDetails-AP, WirelessSnmpDetails-SU, WirelessSnmpDetails-LM
        device_type_match = re.search(r'wirelesssnmpdetails-([a-z]+)', command_lower)
        if device_type_match:
            requested_device_type = device_type_match.group(1).upper()
        else:
            # Pattern 2: WirelessSnmpDetails AP, WirelessSnmpDetails SU, WirelessSnmpDetails LM
            device_type_match = re.search(r'wirelesssnmpdetails\s+([a-z]+)', command_lower)
            if device_type_match:
                requested_device_type = device_type_match.group(1).upper()
            else:
                # Pattern 3: ap_status via SNMP -> AP (SNMP means WirelessSnmpDetails)
                if 'ap_status' in command_lower:
                    requested_device_type = "AP"
                # Pattern 4: su_status via SNMP -> SU (SNMP means WirelessSnmpDetails)
                elif 'su_status' in command_lower:
                    requested_device_type = "SU"
                # Pattern 5: lm_status -> LM (SNMP means WirelessSnmpDetails)
                elif 'lm_status' in command_lower:
                    requested_device_type = "LM"

        if requested_device_type:
            # Extract device type from entry - must match exactly
            entry_device_type = None

            # Check entry for device type in various formats
            # Pattern 1: WirelessSnmpDetails-AP, WirelessSnmpDetails-SU, etc.
            entry_match = re.search(r'wirelesssnmpdetails-([a-z]+)', entry_lower)
            if entry_match:
                entry_device_type = entry_match.group(1).upper()
            else:
                # Pattern 2: WirelessSnmpDetails AP, WirelessSnmpDetails SU, etc.
                entry_match = re.search(r'wirelesssnmpdetails\s+([a-z]+)', entry_lower)
                if entry_match:
                    entry_device_type = entry_match.group(1).upper()
                else:
                    # Pattern 3: ap_status via SNMP, su_status via SNMP, etc.
                    if 'ap_status' in entry_lower:
                        entry_device_type = "AP"
                    elif 'su_status' in entry_lower:
                        entry_device_type = "SU"
                    elif 'lm_status' in entry_lower:
                        entry_device_type = "LM"

            # Only match if device types match exactly
            if entry_device_type == requested_device_type:
                return True
            else:
                # Device types don't match, so this entry should not be included
                return False

    # For non-WirelessSnmpDetails commands, use original matching logic
    # 1. Exact match of cleaned command
    if command_lower in cleaned_cmd or cleaned_cmd in command_lower:
        return True

    # 2. Check if command appears in "Command :" section
    cmd_match = re.search(r'Command\s*:\s*([^\n\r:]+)', entry_text, re.IGNORECASE)
    if cmd_match:
        cmd_from_entry = cmd_match.group(1).strip().lower()
        # For strict matching, check if the command from entry starts with or contains the requested command
        # But avoid partial matches (e.g., "ping" shouldn't match "ping vrf" when searching for "ping vrf")
        if command_lower == cmd_from_entry or cmd_from_entry.startswith(
                command_lower + ' ') or command_lower.startswith(cmd_from_entry + ' '):
            return True
        # Also check if command is contained in entry command (for cases like "show ip route" matching "show ip route vrf")
        if len(command_lower.split()) >= 2 and command_lower in cmd_from_entry:
            return True

    # 3. Check if command words appear in entry (for partial matches like "show ip route")
    command_words = command_lower.split()
    if len(command_words) >= 2:
        # Check if all significant words appear in order
        entry_words = entry_lower.split()
        word_indices = []
        for word in command_words:
            if word in entry_words:
                word_indices.append(entry_words.index(word))

        # If we found words and they appear in order, it's a match
        if word_indices and len(word_indices) == len(command_words):
            # Check if indices are in ascending order (words appear in order)
            if word_indices == sorted(word_indices):
                return True

    # 4. For simple base commands (ping, show), check if they match
    # But only if the command is a single word or very simple
    if len(command_words) == 1:
        base_commands = ['ping', 'show', 'sh']
        if command_lower in base_commands and command_lower in entry_lower:
            # Make sure it's actually the command, not just part of another word
            if re.search(r'\b' + re.escape(command_lower) + r'\b', entry_lower):
                return True

    return False


@app.on_event("startup")
async def startup_event():
    """Initialize extractor and ServiceNow client on startup"""
    global extractor, servicenow_client, worknote_servicenow_client

    # Always use default templates file (ignore TEMPLATES_FILE env var if set)
    # Use default templates file from templates folder
    templates_file = str(DEFAULT_TEMPLATES_FILE)

    if not os.path.exists(templates_file):
        print(f"Error: Templates file not found: {templates_file}")
        print("  Please check the TEMPLATES_FILE path or ensure the default file exists")
        return

    try:
        # Initialize extractor
        try:
            extractor = TicketTemplateExtractor(templates_file=templates_file)
            extractor.load_templates()
            print(f"OK Loaded templates from: {templates_file}")
        except FileNotFoundError:
            error_msg = f"Templates file not found: {templates_file}"
            logging.error(error_msg)
            print(f"FAIL {error_msg}")
            return
        except json.JSONDecodeError as e:
            error_msg = f"Invalid JSON in templates file {templates_file}: {str(e)}"
            logging.error(f"{error_msg}\n{traceback.format_exc()}")
            print(f"FAIL {error_msg}")
            return
        except Exception as e:
            error_msg = f"Failed to initialize extractor: {str(e)}"
            logging.error(f"{error_msg}\n{traceback.format_exc()}")
            print(f"FAIL {error_msg}")
            return

        # Initialize ServiceNow client if credentials are available
        try:
            servicenow_client = ServiceNowClient()
            print(f"OK ServiceNow client initialized")
        except ValueError as e:
            warning_msg = f"ServiceNow client not initialized: {str(e)}"
            logging.warning(warning_msg)
            print(f"WARN {warning_msg}")
            print("  Set SERVICENOW_URL, SERVICENOW_USERNAME, SERVICENOW_PASSWORD to enable ServiceNow API")
        except Exception as e:
            error_msg = f"Unexpected error initializing ServiceNow client: {str(e)}"
            logging.error(f"{error_msg}\n{traceback.format_exc()}")
            print(f"WARN {error_msg}")

        try:
            worknote_servicenow_client = get_worknote_servicenow_client()
            print("OK Work-note ServiceNow client initialized")
        except ValueError as e:
            warning_msg = f"Work-note ServiceNow client not initialized: {str(e)}"
            logging.warning(warning_msg)
            print(f"WARN {warning_msg}")
            print(
                "  Set WORKNOTE_SERVICENOW_URL, WORKNOTE_SERVICENOW_USERNAME, "
                "WORKNOTE_SERVICENOW_PASSWORD to enable populate-and-update"
            )
        except Exception as e:
            error_msg = f"Unexpected error initializing work-note ServiceNow client: {str(e)}"
            logging.error(f"{error_msg}\n{traceback.format_exc()}")
            print(f"WARN {error_msg}")

    except Exception as e:
        error_msg = f"Critical error during server startup: {str(e)}"
        logging.critical(f"{error_msg}\n{traceback.format_exc()}")
        print(f"FAIL {error_msg}")


@app.get("/")
async def root():
    """Health check endpoint"""
    return {
        "status": "running",
        "service": "Ticket Template Extractor MCP Server",
        "version": "1.0.0"
    }


@app.get("/health")
async def health():
    """Health check with service status"""
    return {
        "status": "healthy",
        "extractor_loaded": extractor is not None,
        "servicenow_available": servicenow_client is not None,
        "worknote_servicenow_available": worknote_servicenow_client is not None,
    }


@app.post("/extract")
async def extract_templates(request: ExtractRequest):
    """
    Extract templates for a ticket

    Returns simplified JSON response with only command and success rate
    """
    if not extractor:
        raise HTTPException(
            status_code=503,
            detail=f"Extractor not initialized. Set TEMPLATES_FILE environment variable or ensure {DEFAULT_TEMPLATES_FILE} exists."
        )

    try:
        # Use ServiceNow API if requested and available
        use_servicenow = request.use_servicenow and servicenow_client is not None

        if use_servicenow:
            if not servicenow_client:
                raise HTTPException(
                    status_code=503,
                    detail="ServiceNow client is not available. Please check SERVICENOW_URL, SERVICENOW_USERNAME, and SERVICENOW_PASSWORD environment variables."
                )

            try:
                result = extractor.extract_templates_json(
                    request.ticket_number,
                    use_csv=False,
                    use_servicenow=True,
                    servicenow_client=servicenow_client
                )
            except Exception as e:
                error_msg = f"Failed to extract templates from ServiceNow for ticket {request.ticket_number}: {str(e)}"
                logging.error(f"{error_msg}\n{traceback.format_exc()}")
                raise HTTPException(
                    status_code=500,
                    detail=error_msg
                )
        else:
            try:
                result = extractor.extract_templates_json(request.ticket_number)
            except Exception as e:
                error_msg = f"Failed to extract templates for ticket {request.ticket_number}: {str(e)}"
                logging.error(f"{error_msg}\n{traceback.format_exc()}")
                raise HTTPException(
                    status_code=500,
                    detail=error_msg
                )

        if not result:
            return JSONResponse(
                status_code=404,
                content={
                    "Case_Number": request.ticket_number,
                    "status": "not_found",
                    "error": f"Ticket {request.ticket_number} not found or has no journal entries",
                    "commands": []
                }
            )

        # Simplify result (only command and success rate)
        try:
            simplified = simplify_template_result(result)
        except Exception as e:
            error_msg = f"Failed to simplify template result: {str(e)}"
            logging.error(f"{error_msg}\n{traceback.format_exc()}")
            raise HTTPException(
                status_code=500,
                detail=error_msg
            )

        # Also process unmatched journal entries that contain WirelessSnmpDetails or other command patterns
        # But only if they don't already have a template match
        if use_servicenow and servicenow_client:
            try:
                journal_entries = servicenow_client.get_ticket_journal_entries(request.ticket_number)
                unmatched_commands = extract_unmatched_commands(journal_entries, simplified.get("commands", []))
                # Only add unmatched commands that don't duplicate template-matched ones
                # Filter out any that would have template_id: null if a template match exists
                for unmatched in unmatched_commands:
                    # Check if this command is already covered by a template match
                    is_duplicate = False
                    unmatched_cmd = unmatched.get("command", "").strip()
                    for existing_cmd in simplified.get("commands", []):
                        if existing_cmd.get("template_id") and existing_cmd.get("template_id") is not None:
                            existing_cmd_text = existing_cmd.get("command", "").strip()
                            # If commands are similar (same WirelessSnmpDetails type), skip the unmatched one
                            if "WirelessSnmpDetails" in unmatched_cmd and "WirelessSnmpDetails" in existing_cmd_text:
                                # Check if same device type
                                if ("-AP" in unmatched_cmd and "-AP" in existing_cmd_text) or \
                                        ("-SU" in unmatched_cmd and "-SU" in existing_cmd_text):
                                    is_duplicate = True
                                    break

                    if not is_duplicate:
                        simplified["commands"].append(unmatched)
            except Exception as e:
                error_msg = f"Warning: Could not fetch journal entries for unmatched commands: {str(e)}"
                logging.warning(f"{error_msg}\n{traceback.format_exc()}")

        # Filter out any commands with template_id: null (keep only template-matched commands)
        simplified["commands"] = [
            cmd for cmd in simplified.get("commands", [])
            if cmd.get("template_id") is not None
        ]

        # Remove duplicate commands based on entire value (most reliable way to detect duplicates)
        # Use a set to track seen commands by value
        seen_values = set()
        deduplicated_commands = []
        for cmd in simplified["commands"]:
            # Use value as the unique key for deduplication
            value = cmd.get("value", "")
            if value and value not in seen_values:
                seen_values.add(value)
                deduplicated_commands.append(cmd)
            elif not value:
                # Fallback: if no value, use command + template_id + sys_created_on + sys_created_by
                cmd_key = (
                    cmd.get("command", ""),
                    cmd.get("template_id", ""),
                    cmd.get("sys_created_on", ""),
                    cmd.get("sys_created_by", "")
                )
                if cmd_key not in seen_values:
                    seen_values.add(str(cmd_key))  # Convert to string for set
                    deduplicated_commands.append(cmd)

        simplified["commands"] = deduplicated_commands

        # Save simplified result to file if requested
        output_file = request.output_file or os.getenv('OUTPUT_FILE', 'templates.json')
        if output_file:
            try:
                with open(output_file, 'w', encoding='utf-8') as f:
                    json.dump(simplified, f, indent=2, ensure_ascii=False)
            except Exception as e:
                error_msg = f"Failed to save output file {output_file}: {str(e)}"
                logging.warning(f"{error_msg}\n{traceback.format_exc()}")

        simplified['output_file'] = output_file

        return simplified

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "Case_Number": request.ticket_number,
                "status": "error",
                "error": str(e),
                "commands": []
            }
        )


@app.post("/getJournalEntries")
async def get_journal_entries(request: GetJournalEntriesRequest):
    """
    Get journal entries filtered by command for a specific case

    This endpoint:
    1. Fetches journal entries for the given case number
    2. Filters entries that match the specified command
    3. Matches filtered entries to templates
    4. Returns only matching entries with template details

    Returns regular JSON response (not SSE).
    For SSE streaming, use GET /getJournalEntries/stream

    Example:
        POST /getJournalEntries
        {
            "case_number": "CS4539394M",
            "command": "ping vrf",
            "use_servicenow": true
        }
    """
    if not extractor:
        raise HTTPException(
            status_code=503,
            detail=f"Extractor not initialized. Set TEMPLATES_FILE environment variable or ensure {DEFAULT_TEMPLATES_FILE} exists."
        )

    try:
        # Use ServiceNow API if requested and available
        use_servicenow = request.use_servicenow and servicenow_client is not None

        if use_servicenow:
            if not servicenow_client:
                raise HTTPException(
                    status_code=503,
                    detail="ServiceNow client is not available. Please check SERVICENOW_URL, SERVICENOW_USERNAME, and SERVICENOW_PASSWORD environment variables."
                )

            try:
                # Get journal entries from ServiceNow
                journal_entries = servicenow_client.get_ticket_journal_entries(request.case_number)
            except Exception as e:
                error_msg = f"Failed to fetch journal entries from ServiceNow for case {request.case_number}: {str(e)}"
                logging.error(f"{error_msg}\n{traceback.format_exc()}")
                raise HTTPException(
                    status_code=500,
                    detail=error_msg
                )
        else:
            # For non-ServiceNow mode, we'd need to load from CSV/JSON
            # This is not fully implemented for this endpoint
            raise HTTPException(
                status_code=400,
                detail="This endpoint requires ServiceNow API. Set use_servicenow=true and configure ServiceNow credentials."
            )

        if not journal_entries:
            return JSONResponse(
                status_code=404,
                content={
                    "Case_Number": request.case_number,
                    "command": request.command,
                    "status": "not_found",
                    "error": f"No journal entries found for case {request.case_number}",
                    "entries": []
                }
            )

        # Filter entries that match the command
        matching_entries = []
        for entry in journal_entries:
            entry_text = entry.get("text", "") or entry.get("value", "")
            if entry_text and match_command_to_entry(request.command, entry_text):
                matching_entries.append(entry)

        if not matching_entries:
            return JSONResponse(
                status_code=200,
                content={
                    "Case_Number": request.case_number,
                    "command": request.command,
                    "status": "no_match",
                    "message": f"No journal entries found matching command '{request.command}'",
                    "entries": []
                }
            )

        # Process matching entries through template extraction
        results = []
        for entry in matching_entries:
            entry_text = entry.get("text", "") or entry.get("value", "")
            if not entry_text.strip():
                continue

            # Try to match entry to template
            match = extractor.encoder.match_entry_to_template(entry_text)

            # If no template match, try normalized text
            if not match:
                normalized_text = extractor._normalize_entry_text(entry_text)
                match = extractor.encoder.match_entry_to_template(normalized_text)

            # Build result entry
            # ServiceNow returns: created_on, created_by, field, value
            # Map to: sys_created_on, sys_created_by, element
            result_entry = {
                "command": clean_command(entry_text),
                "template_id": match['template_id'] if match else None,
                "pattern": match['template_pattern'] if match else None,
                "Case_Number": request.case_number,
                "element": entry.get("field", entry.get("element", "work_notes")),
                "sys_created_on": entry.get("created_on", entry.get("sys_created_on", "")),
                "sys_created_by": entry.get("created_by", entry.get("sys_created_by", "")),
                "value": entry_text,
                "variables": match['extracted_variables'] if match else {},
                "parameters": extract_command_parameters(entry_text, entry_text)
            }

            # Extract success rate if available
            success_rate = extract_success_rate(entry_text)
            if success_rate:
                result_entry["success_rate"] = success_rate

            # Extract failure status
            failure_info = detect_failure_status(entry_text, success_rate, entry_text)
            if failure_info["status"] != "unknown":
                result_entry["failure_status"] = {
                    "status": failure_info["status"],
                    "failure_reason": failure_info.get("failure_reason"),
                    "error_messages": failure_info.get("error_messages", [])
                }

            # For WirelessSnmpDetails, extract additional details
            if "WirelessSnmpDetails" in entry_text:
                wireless_details = extract_wireless_snmp_details(entry_text)
                if wireless_details:
                    result_entry["variables"].update(wireless_details)
                    result_entry["parameters"]["wireless_snmp_details"] = wireless_details

            # Only add entries that have a template match (template_id is not null)
            if result_entry.get("template_id") is not None:
                results.append(result_entry)

        # Sort by sys_created_on timestamp (latest first) and return only the latest entry
        if results:
            def parse_timestamp(ts_str):
                """Parse timestamp in format 'MM/DD/YYYY HH:MM:SS AM/PM' to comparable value"""
                if not ts_str:
                    return (0, 0, 0, 0, 0, 0, 0)  # Return minimum value for empty timestamps
                try:
                    # Format: "08/05/2025 01:34:01 PM"
                    parts = ts_str.split()
                    if len(parts) < 2:
                        return (0, 0, 0, 0, 0, 0, 0)

                    date_part = parts[0]  # "08/05/2025"
                    time_part = parts[1] if len(parts) > 1 else "00:00:00"  # "01:34:01"
                    am_pm = parts[2].upper() if len(parts) > 2 else "AM"  # "PM"

                    # Parse date
                    date_parts = date_part.split('/')
                    if len(date_parts) != 3:
                        return (0, 0, 0, 0, 0, 0, 0)
                    month, day, year = int(date_parts[0]), int(date_parts[1]), int(date_parts[2])

                    # Parse time
                    time_parts = time_part.split(':')
                    if len(time_parts) != 3:
                        return (0, 0, 0, 0, 0, 0, 0)
                    hour, minute, second = int(time_parts[0]), int(time_parts[1]), int(time_parts[2])

                    # Convert to 24-hour format
                    if am_pm == "PM" and hour != 12:
                        hour += 12
                    elif am_pm == "AM" and hour == 12:
                        hour = 0

                    # Return tuple for sorting (year, month, day, hour, minute, second)
                    return (year, month, day, hour, minute, second)
                except (ValueError, IndexError, AttributeError):
                    return (0, 0, 0, 0, 0, 0, 0)  # Return minimum value for invalid timestamps

            # Sort by sys_created_on descending (latest first)
            results.sort(key=lambda x: parse_timestamp(x.get("sys_created_on", "")), reverse=True)

            # Return only the latest entry
            results = [results[0]]

        response_content = {
            "Case_Number": request.case_number,
            "command": request.command,
            "status": "success",
            "entries_count": len(results),
            "entries": results
        }

        # Save to file if requested
        output_file = request.output_file or os.getenv('OUTPUT_FILE')
        if output_file:
            try:
                with open(output_file, 'w', encoding='utf-8') as f:
                    json.dump(response_content, f, indent=2, ensure_ascii=False)
                response_content['output_file'] = output_file
            except Exception as e:
                error_msg = f"Failed to save output file {output_file}: {str(e)}"
                logging.warning(f"{error_msg}\n{traceback.format_exc()}")
                response_content['output_file_error'] = error_msg

        return JSONResponse(
            status_code=200,
            content=response_content
        )

    except HTTPException:
        raise
    except Exception as e:
        error_msg = f"Error processing journal entries for case {request.case_number}: {str(e)}"
        logging.error(f"{error_msg}\n{traceback.format_exc()}")
        return JSONResponse(
            status_code=500,
            content={
                "Case_Number": request.case_number,
                "command": request.command,
                "status": "error",
                "error": error_msg,
                "entries": []
            }
        )


@app.get("/getJournalEntries")
async def get_journal_entries_get(
        case_number: str = Query(..., description="Case number (e.g., CS4539394M)"),
        command: str = Query(..., description="Command to filter by (e.g., 'ping', 'WirelessSnmpDetails-AP')"),
        use_servicenow: bool = Query(True, description="Use ServiceNow API (default: True)"),
        output_file: Optional[str] = Query(None, description="Output file path (optional)"),
        format: str = Query("json", description="Response format: 'json' (default) or 'stream' for SSE")
):
    """
    Get journal entries filtered by command (GET endpoint)

    Returns JSON response by default. Set format=stream for SSE streaming.

    Example:
        GET /getJournalEntries?case_number=CS4539394M&command=WirelessSnmpDetails-AP&format=json
    """
    if format.lower() == "stream":
        # Redirect to stream endpoint
        return await get_journal_entries_stream(case_number, command, use_servicenow, output_file)

    # Return JSON response (same logic as POST endpoint)
    if not extractor:
        raise HTTPException(
            status_code=503,
            detail=f"Extractor not initialized. Set TEMPLATES_FILE environment variable or ensure {DEFAULT_TEMPLATES_FILE} exists."
        )

    try:
        # Use ServiceNow API if requested and available
        use_sn = use_servicenow and servicenow_client is not None

        if use_sn:
            if not servicenow_client:
                raise HTTPException(
                    status_code=503,
                    detail="ServiceNow client is not available. Please check SERVICENOW_URL, SERVICENOW_USERNAME, and SERVICENOW_PASSWORD environment variables."
                )

            try:
                # Get journal entries from ServiceNow
                journal_entries = servicenow_client.get_ticket_journal_entries(case_number)
            except Exception as e:
                error_msg = f"Failed to fetch journal entries from ServiceNow for case {case_number}: {str(e)}"
                logging.error(f"{error_msg}\n{traceback.format_exc()}")
                raise HTTPException(
                    status_code=500,
                    detail=error_msg
                )
        else:
            raise HTTPException(
                status_code=400,
                detail="This endpoint requires ServiceNow API. Set use_servicenow=true and configure ServiceNow credentials."
            )

        if not journal_entries:
            return JSONResponse(
                status_code=404,
                content={
                    "Case_Number": case_number,
                    "command": command,
                    "status": "not_found",
                    "error": f"No journal entries found for case {case_number}",
                    "entries": []
                }
            )

        # Filter entries that match the command
        matching_entries = []
        for entry in journal_entries:
            entry_text = entry.get("text", "") or entry.get("value", "")
            if entry_text and match_command_to_entry(command, entry_text):
                matching_entries.append(entry)

        if not matching_entries:
            return JSONResponse(
                status_code=200,
                content={
                    "Case_Number": case_number,
                    "command": command,
                    "status": "no_match",
                    "message": f"No journal entries found matching command '{command}'",
                    "entries": []
                }
            )

        # Process matching entries through template extraction
        results = []
        for entry in matching_entries:
            entry_text = entry.get("text", "") or entry.get("value", "")
            if not entry_text.strip():
                continue

            # Try to match entry to template
            match = extractor.encoder.match_entry_to_template(entry_text)

            # If no template match, try normalized text
            if not match:
                normalized_text = extractor._normalize_entry_text(entry_text)
                match = extractor.encoder.match_entry_to_template(normalized_text)

            # Build result entry
            result_entry = {
                "command": clean_command(entry_text),
                "template_id": match['template_id'] if match else None,
                "pattern": match['template_pattern'] if match else None,
                "Case_Number": case_number,
                "element": entry.get("field", entry.get("element", "work_notes")),
                "sys_created_on": entry.get("created_on", entry.get("sys_created_on", "")),
                "sys_created_by": entry.get("created_by", entry.get("sys_created_by", "")),
                "value": entry_text,
                "variables": match['extracted_variables'] if match else {},
                "parameters": extract_command_parameters(entry_text, entry_text)
            }

            # Extract success rate if available
            success_rate = extract_success_rate(entry_text)
            if success_rate:
                result_entry["success_rate"] = success_rate

            # Extract failure status
            failure_info = detect_failure_status(entry_text, success_rate, entry_text)
            if failure_info["status"] != "unknown":
                result_entry["failure_status"] = {
                    "status": failure_info["status"],
                    "failure_reason": failure_info.get("failure_reason"),
                    "error_messages": failure_info.get("error_messages", [])
                }

            # For WirelessSnmpDetails, extract additional details
            if "WirelessSnmpDetails" in entry_text:
                wireless_details = extract_wireless_snmp_details(entry_text)
                if wireless_details:
                    result_entry["variables"].update(wireless_details)
                    result_entry["parameters"]["wireless_snmp_details"] = wireless_details

            # Only add entries that have a template match (template_id is not null)
            if result_entry.get("template_id") is not None:
                results.append(result_entry)

        # Sort by sys_created_on timestamp (latest first) and return only the latest entry
        if results:
            def parse_timestamp(ts_str):
                """Parse timestamp in format 'MM/DD/YYYY HH:MM:SS AM/PM' to comparable value"""
                if not ts_str:
                    return (0, 0, 0, 0, 0, 0, 0)  # Return minimum value for empty timestamps
                try:
                    # Format: "08/05/2025 01:34:01 PM"
                    parts = ts_str.split()
                    if len(parts) < 2:
                        return (0, 0, 0, 0, 0, 0, 0)

                    date_part = parts[0]  # "08/05/2025"
                    time_part = parts[1] if len(parts) > 1 else "00:00:00"  # "01:34:01"
                    am_pm = parts[2].upper() if len(parts) > 2 else "AM"  # "PM"

                    # Parse date
                    date_parts = date_part.split('/')
                    if len(date_parts) != 3:
                        return (0, 0, 0, 0, 0, 0, 0)
                    month, day, year = int(date_parts[0]), int(date_parts[1]), int(date_parts[2])

                    # Parse time
                    time_parts = time_part.split(':')
                    if len(time_parts) != 3:
                        return (0, 0, 0, 0, 0, 0, 0)
                    hour, minute, second = int(time_parts[0]), int(time_parts[1]), int(time_parts[2])

                    # Convert to 24-hour format
                    if am_pm == "PM" and hour != 12:
                        hour += 12
                    elif am_pm == "AM" and hour == 12:
                        hour = 0

                    # Return tuple for sorting (year, month, day, hour, minute, second)
                    return (year, month, day, hour, minute, second)
                except (ValueError, IndexError, AttributeError):
                    return (0, 0, 0, 0, 0, 0, 0)  # Return minimum value for invalid timestamps

            # Sort by sys_created_on descending (latest first)
            results.sort(key=lambda x: parse_timestamp(x.get("sys_created_on", "")), reverse=True)

            # Return only the latest entry
            results = [results[0]]

        response_content = {
            "Case_Number": case_number,
            "command": command,
            "status": "success",
            "entries_count": len(results),
            "entries": results
        }

        # Save to file if requested
        output_file_path = output_file or os.getenv('OUTPUT_FILE')
        if output_file_path:
            try:
                with open(output_file_path, 'w', encoding='utf-8') as f:
                    json.dump(response_content, f, indent=2, ensure_ascii=False)
                response_content['output_file'] = output_file_path
            except Exception as e:
                error_msg = f"Failed to save output file {output_file_path}: {str(e)}"
                logging.warning(f"{error_msg}\n{traceback.format_exc()}")
                response_content['output_file_error'] = error_msg

        return JSONResponse(
            status_code=200,
            content=response_content
        )

    except HTTPException:
        raise
    except Exception as e:
        error_msg = f"Error processing journal entries for case {case_number}: {str(e)}"
        logging.error(f"{error_msg}\n{traceback.format_exc()}")
        return JSONResponse(
            status_code=500,
            content={
                "Case_Number": case_number,
                "command": command,
                "status": "error",
                "error": error_msg,
                "entries": []
            }
        )


@app.get("/getJournalEntries/stream")
async def get_journal_entries_stream(
        case_number: str = Query(..., description="Case number (e.g., CS4539394M)"),
        command: str = Query(..., description="Command to filter by (e.g., 'ping', 'WirelessSnmpDetails-AP')"),
        use_servicenow: bool = Query(True, description="Use ServiceNow API (default: True)"),
        output_file: Optional[str] = Query(None, description="Output file path (optional)")
):
    """
    Get journal entries filtered by command with SSE streaming

    This endpoint streams progress updates and results via Server-Sent Events (SSE).
    It provides the same functionality as POST /getJournalEntries but with streaming.

    Example:
        GET /getJournalEntries/stream?case_number=CS4539394M&command=WirelessSnmpDetails-AP&use_servicenow=true

    SSE Event Types:
        - 'status': Progress updates
        - 'entry': Individual journal entry found
        - 'complete': Final result with all entries
        - 'error': Error occurred
    """
    if not extractor:
        raise HTTPException(
            status_code=503,
            detail=f"Extractor not initialized. Set TEMPLATES_FILE environment variable or ensure {DEFAULT_TEMPLATES_FILE} exists."
        )

    async def generate():
        try:
            # Send initial status
            yield f"data: {json.dumps({'type': 'status', 'message': f'Starting journal entry extraction for case {case_number}...', 'case_number': case_number, 'command': command})}\n\n"

            # Use ServiceNow API if requested and available
            use_sn = use_servicenow and servicenow_client is not None

            if use_sn:
                if not servicenow_client:
                    yield f"data: {json.dumps({'type': 'error', 'message': 'ServiceNow client is not available. Please check SERVICENOW_URL, SERVICENOW_USERNAME, and SERVICENOW_PASSWORD environment variables.'})}\n\n"
                    return

                yield f"data: {json.dumps({'type': 'status', 'message': 'Fetching journal entries from ServiceNow...'})}\n\n"
                try:
                    # Get journal entries from ServiceNow
                    journal_entries = servicenow_client.get_ticket_journal_entries(case_number)
                except Exception as e:
                    error_msg = f"Failed to fetch journal entries from ServiceNow for case {case_number}: {str(e)}"
                    logging.error(f"{error_msg}\n{traceback.format_exc()}")
                    yield f"data: {json.dumps({'type': 'error', 'message': error_msg})}\n\n"
                    return
            else:
                yield f"data: {json.dumps({'type': 'error', 'message': 'This endpoint requires ServiceNow API. Set use_servicenow=true and configure ServiceNow credentials.'})}\n\n"
                return

            if not journal_entries:
                yield f"data: {json.dumps({'type': 'error', 'message': f'No journal entries found for case {case_number}', 'status': 'not_found'})}\n\n"
                return

            yield f"data: {json.dumps({'type': 'status', 'message': f'Found {len(journal_entries)} journal entries. Filtering by command...'})}\n\n"

            # Filter entries that match the command
            matching_entries = []
            for entry in journal_entries:
                entry_text = entry.get("text", "") or entry.get("value", "")
                if entry_text and match_command_to_entry(command, entry_text):
                    matching_entries.append(entry)

            if not matching_entries:
                message = f"No journal entries found matching command '{command}'"
                yield f"data: {json.dumps({'type': 'complete', 'Case_Number': case_number, 'command': command, 'status': 'no_match', 'message': message, 'entries': [], 'entries_count': 0})}\n\n"
                return

            yield f"data: {json.dumps({'type': 'status', 'message': f'Found {len(matching_entries)} matching entries. Processing templates...'})}\n\n"

            # Process matching entries through template extraction
            results = []
            for idx, entry in enumerate(matching_entries, 1):
                entry_text = entry.get("text", "") or entry.get("value", "")
                if not entry_text.strip():
                    continue

                # Try to match entry to template
                match = extractor.encoder.match_entry_to_template(entry_text)

                # If no template match, try normalized text
                if not match:
                    normalized_text = extractor._normalize_entry_text(entry_text)
                    match = extractor.encoder.match_entry_to_template(normalized_text)

                # Build result entry
                result_entry = {
                    "command": clean_command(entry_text),
                    "template_id": match['template_id'] if match else None,
                    "pattern": match['template_pattern'] if match else None,
                    "Case_Number": case_number,
                    "element": entry.get("field", entry.get("element", "work_notes")),
                    "sys_created_on": entry.get("created_on", entry.get("sys_created_on", "")),
                    "sys_created_by": entry.get("created_by", entry.get("sys_created_by", "")),
                    "value": entry_text,
                    "variables": match['extracted_variables'] if match else {},
                    "parameters": extract_command_parameters(entry_text, entry_text)
                }

                # Extract success rate if available
                success_rate = extract_success_rate(entry_text)
                if success_rate:
                    result_entry["success_rate"] = success_rate

                # Extract failure status
                failure_info = detect_failure_status(entry_text, success_rate, entry_text)
                if failure_info["status"] != "unknown":
                    result_entry["failure_status"] = {
                        "status": failure_info["status"],
                        "failure_reason": failure_info.get("failure_reason"),
                        "error_messages": failure_info.get("error_messages", [])
                    }

                # For WirelessSnmpDetails, extract additional details
                if "WirelessSnmpDetails" in entry_text:
                    wireless_details = extract_wireless_snmp_details(entry_text)
                    if wireless_details:
                        result_entry["variables"].update(wireless_details)
                        result_entry["parameters"]["wireless_snmp_details"] = wireless_details

                # Only add entries that have a template match (template_id is not null)
                if result_entry.get("template_id") is not None:
                    results.append(result_entry)
                    # Note: We'll filter to latest entry at the end, so don't stream individual entries

            # Sort by sys_created_on timestamp (latest first) and return only the latest entry
            if results:
                def parse_timestamp(ts_str):
                    """Parse timestamp in format 'MM/DD/YYYY HH:MM:SS AM/PM' to comparable value"""
                    if not ts_str:
                        return (0, 0, 0, 0, 0, 0, 0)  # Return minimum value for empty timestamps
                    try:
                        # Format: "08/05/2025 01:34:01 PM"
                        parts = ts_str.split()
                        if len(parts) < 2:
                            return (0, 0, 0, 0, 0, 0, 0)

                        date_part = parts[0]  # "08/05/2025"
                        time_part = parts[1] if len(parts) > 1 else "00:00:00"  # "01:34:01"
                        am_pm = parts[2].upper() if len(parts) > 2 else "AM"  # "PM"

                        # Parse date
                        date_parts = date_part.split('/')
                        if len(date_parts) != 3:
                            return (0, 0, 0, 0, 0, 0, 0)
                        month, day, year = int(date_parts[0]), int(date_parts[1]), int(date_parts[2])

                        # Parse time
                        time_parts = time_part.split(':')
                        if len(time_parts) != 3:
                            return (0, 0, 0, 0, 0, 0, 0)
                        hour, minute, second = int(time_parts[0]), int(time_parts[1]), int(time_parts[2])

                        # Convert to 24-hour format
                        if am_pm == "PM" and hour != 12:
                            hour += 12
                        elif am_pm == "AM" and hour == 12:
                            hour = 0

                        # Return tuple for sorting (year, month, day, hour, minute, second)
                        return (year, month, day, hour, minute, second)
                    except (ValueError, IndexError, AttributeError):
                        return (0, 0, 0, 0, 0, 0, 0)  # Return minimum value for invalid timestamps

                # Sort by sys_created_on descending (latest first)
                results.sort(key=lambda x: parse_timestamp(x.get("sys_created_on", "")), reverse=True)

                # Return only the latest entry
                results = [results[0]]

            response_content = {
                "Case_Number": case_number,
                "command": command,
                "status": "success",
                "entries_count": len(results),
                "entries": results
            }

            # Save to file if requested
            output_file_path = output_file or os.getenv('OUTPUT_FILE')
            if output_file_path:
                try:
                    with open(output_file_path, 'w', encoding='utf-8') as f:
                        json.dump(response_content, f, indent=2, ensure_ascii=False)
                    response_content['output_file'] = output_file_path
                    yield f"data: {json.dumps({'type': 'status', 'message': f'Saved output to {output_file_path}'})}\n\n"
                except Exception as e:
                    error_msg = f"Failed to save output file {output_file_path}: {str(e)}"
                    logging.warning(f"{error_msg}\n{traceback.format_exc()}")
                    response_content['output_file_error'] = error_msg

            # Send final complete message
            yield f"data: {json.dumps({'type': 'complete', **response_content})}\n\n"

        except HTTPException as e:
            error_msg = f"HTTP Error {e.status_code}: {e.detail}"
            logging.error(f"{error_msg}\n{traceback.format_exc()}")
            yield f"data: {json.dumps({'type': 'error', 'message': error_msg, 'status_code': e.status_code})}\n\n"
        except Exception as e:
            error_msg = f"Error processing journal entries for case {case_number}: {str(e)}"
            logging.error(f"{error_msg}\n{traceback.format_exc()}")
            yield f"data: {json.dumps({'type': 'error', 'message': error_msg, 'error_type': type(e).__name__})}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )


@app.get("/schemas/templates")
async def get_all_template_schemas_endpoint():
    """
    Get all template variable schemas

    Returns a dictionary mapping template IDs to their schema definitions,
    including variable descriptions, parameter lists, and optional fields.

    Example response:
        {
            "TMPL_089": {
                "description": "WirelessSnmpDetails-AP",
                "pattern": "Executed WirelessSnmpDetails-AP on device {device}",
                "variables": {...},
                "parameters": [...],
                "optional_fields": [...]
            },
            ...
        }
    """
    return JSONResponse(
        status_code=200,
        content={
            "schemas": get_all_template_schemas(),
            "total_templates": len(TEMPLATE_VARIABLE_SCHEMAS)
        }
    )


@app.get("/schemas/templates/{template_id}")
async def get_template_schema_endpoint(template_id: str):
    """
    Get schema for a specific template

    Args:
        template_id: Template ID (e.g., 'TMPL_089')

    Returns:
        Schema definition for the specified template, or 404 if not found
    """
    schema = get_template_schema(template_id)
    if not schema:
        raise HTTPException(
            status_code=404,
            detail=f"Template schema not found for {template_id}"
        )

    return JSONResponse(
        status_code=200,
        content={
            "template_id": template_id,
            "schema": schema
        }
    )


@app.get("/schemas/input")
async def get_input_schemas():
    """
    Get input schemas for all endpoints

    Returns JSON Schema definitions for input models that external systems
    can use to validate requests.
    """
    return JSONResponse(
        status_code=200,
        content={
            "getJournalEntries": GetJournalEntriesInput.model_json_schema(),
            "extract": ExtractTemplatesInput.model_json_schema(),
            "updateCaseFltWorkNotes": UpdateCaseFltWorkNotesInput.model_json_schema(),
            "description": "Input schemas for API endpoints"
        }
    )


@app.get("/schemas/output")
async def get_output_schemas():
    """
    Get output schemas for all endpoints

    Returns JSON Schema definitions for output models that external systems
    can use to validate responses.
    """
    return JSONResponse(
        status_code=200,
        content={
            "getJournalEntries": GetJournalEntriesOutput.model_json_schema(),
            "extract": ExtractTemplatesOutput.model_json_schema(),
            "updateCaseFltWorkNotes": UpdateCaseFltWorkNotesOutput.model_json_schema(),
            "description": "Output schemas for API endpoints"
        }
    )


@app.get("/schemas")
async def get_all_schemas():
    """
    Get all schemas (input, output, and templates) in one response

    This endpoint provides a complete schema reference for external API integration.
    """
    return JSONResponse(
        status_code=200,
        content={
            "input": {
                "getJournalEntries": GetJournalEntriesInput.model_json_schema(),
                "extract": ExtractTemplatesInput.model_json_schema(),
                "updateCaseFltWorkNotes": UpdateCaseFltWorkNotesInput.model_json_schema()
            },
            "output": {
                "getJournalEntries": GetJournalEntriesOutput.model_json_schema(),
                "extract": ExtractTemplatesOutput.model_json_schema(),
                "updateCaseFltWorkNotes": UpdateCaseFltWorkNotesOutput.model_json_schema()
            },
            "templates": get_all_template_schemas(),
            "description": "Complete API schema reference for external integration"
        }
    )


@app.get("/extract/stream")
async def extract_templates_stream(
        ticket_number: str = Query(..., description="Ticket number"),
        templates_file: Optional[str] = Query(None, description="Templates file path"),
        use_servicenow: bool = Query(True, description="Use ServiceNow API")
):
    """
    Extract templates with SSE streaming

    Streams progress updates and final result via Server-Sent Events
    """
    if not extractor:
        raise HTTPException(
            status_code=503,
            detail="Extractor not initialized"
        )

    async def generate():
        try:
            # Send initial status
            yield f"data: {json.dumps({'type': 'status', 'message': 'Starting extraction...', 'ticket_number': ticket_number})}\n\n"

            # Use ServiceNow API if requested and available
            use_sn = use_servicenow and servicenow_client is not None

            if use_sn:
                yield f"data: {json.dumps({'type': 'status', 'message': 'Fetching from ServiceNow API...'})}\n\n"
                result = extractor.extract_templates_json(
                    ticket_number,
                    use_csv=False,
                    use_servicenow=True,
                    servicenow_client=servicenow_client
                )
            else:
                yield f"data: {json.dumps({'type': 'status', 'message': 'Loading from CSV/JSON files...'})}\n\n"
                result = extractor.extract_templates_json(ticket_number)

            if not result:
                yield f"data: {json.dumps({'type': 'error', 'message': 'Ticket not found or no journal entries'})}\n\n"
                return

            # Simplify result
            simplified = simplify_template_result(result)

            # Also process unmatched journal entries (but filter out template_id: null at the end)
            if use_sn and servicenow_client:
                try:
                    journal_entries = servicenow_client.get_ticket_journal_entries(ticket_number)
                    unmatched_commands = extract_unmatched_commands(journal_entries, simplified.get("commands", []))
                    # Only add unmatched commands that don't duplicate template-matched ones
                    for unmatched in unmatched_commands:
                        is_duplicate = False
                        unmatched_cmd = unmatched.get("command", "").strip()
                        for existing_cmd in simplified.get("commands", []):
                            if existing_cmd.get("template_id") and existing_cmd.get("template_id") is not None:
                                existing_cmd_text = existing_cmd.get("command", "").strip()
                                if "WirelessSnmpDetails" in unmatched_cmd and "WirelessSnmpDetails" in existing_cmd_text:
                                    if ("-AP" in unmatched_cmd and "-AP" in existing_cmd_text) or \
                                            ("-SU" in unmatched_cmd and "-SU" in existing_cmd_text):
                                        is_duplicate = True
                                        break
                        if not is_duplicate:
                            simplified["commands"].append(unmatched)
                except Exception as e:
                    error_msg = f"Warning: Could not fetch journal entries for unmatched commands: {str(e)}"
                    logging.warning(f"{error_msg}\n{traceback.format_exc()}")

            # Filter out any commands with template_id: null (keep only template-matched commands)
            simplified["commands"] = [
                cmd for cmd in simplified.get("commands", [])
                if cmd.get("template_id") is not None
            ]

            # Remove duplicate commands based on entire value (most reliable way to detect duplicates)
            seen_values = set()
            deduplicated_commands = []
            for cmd in simplified["commands"]:
                # Use value as the unique key for deduplication
                value = cmd.get("value", "")
                if value and value not in seen_values:
                    seen_values.add(value)
                    deduplicated_commands.append(cmd)
                elif not value:
                    # Fallback: if no value, use command + template_id + sys_created_on + sys_created_by
                    cmd_key = (
                        cmd.get("command", ""),
                        cmd.get("template_id", ""),
                        cmd.get("sys_created_on", ""),
                        cmd.get("sys_created_by", "")
                    )
                    if cmd_key not in seen_values:
                        seen_values.add(str(cmd_key))  # Convert to string for set
                        deduplicated_commands.append(cmd)

            simplified["commands"] = deduplicated_commands
            commands = simplified.get('commands', [])

            # Send summary
            yield f"data: {json.dumps({'type': 'summary', 'data': {'total_commands': len(commands)}})}\n\n"

            # Send commands one by one
            for i, cmd in enumerate(commands, 1):
                yield f"data: {json.dumps({'type': 'command', 'index': i, 'total': len(commands), 'data': cmd})}\n\n"
                await asyncio.sleep(0.1)  # Small delay for streaming effect

            # Send final result (simplified)
            output_file = os.getenv('OUTPUT_FILE', 'templates.json')
            if output_file:
                try:
                    # Save simplified result to file
                    with open(output_file, 'w', encoding='utf-8') as f:
                        json.dump(simplified, f, indent=2, ensure_ascii=False)
                except Exception as e:
                    error_msg = f"Failed to save output file {output_file}: {str(e)}"
                    logging.warning(f"{error_msg}\n{traceback.format_exc()}")

            simplified['output_file'] = output_file
            yield f"data: {json.dumps({'type': 'complete', 'Case_Number': ticket_number, 'output_file': output_file, 'result': simplified})}\n\n"

        except HTTPException as e:
            error_msg = f"HTTP Error {e.status_code}: {e.detail}"
            logging.error(f"{error_msg}\n{traceback.format_exc()}")
            yield f"data: {json.dumps({'type': 'error', 'message': error_msg, 'status_code': e.status_code})}\n\n"
        except Exception as e:
            error_msg = f"Failed to extract templates: {str(e)}"
            logging.error(f"{error_msg}\n{traceback.format_exc()}")
            yield f"data: {json.dumps({'type': 'error', 'message': error_msg, 'error_type': type(e).__name__})}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )


@app.get("/tickets", response_model=TicketListResponse)
async def list_tickets(
        limit: int = Query(10, ge=1, le=100),
        query: Optional[str] = Query(None),
        status: Optional[str] = Query(None)
):
    """
    Get list of tickets from ServiceNow

    Returns list of ticket numbers
    """
    if not servicenow_client:
        raise HTTPException(
            status_code=503,
            detail="ServiceNow client not available. Set SERVICENOW_URL, SERVICENOW_USERNAME, SERVICENOW_PASSWORD"
        )

    try:
        # Build query if status provided
        sn_query = query
        if status and not query:
            sn_query = f"state={status}"

        tickets = servicenow_client.get_ticket_numbers(query=sn_query, limit=limit)

        return TicketListResponse(
            tickets=tickets,
            count=len(tickets)
        )

    except HTTPException:
        raise
    except Exception as e:
        error_msg = f"Failed to list tickets: {str(e)}"
        logging.error(f"{error_msg}\n{traceback.format_exc()}")
        raise HTTPException(
            status_code=500,
            detail=error_msg
        )


@app.get("/tickets/{ticket_number}/journal")
async def get_journal_entries(ticket_number: str):
    """
    Get journal entries for a specific ticket
    """
    if not servicenow_client:
        raise HTTPException(
            status_code=503,
            detail="ServiceNow client not available"
        )

    try:
        journal_entries = servicenow_client.get_ticket_journal_entries(ticket_number)

        return {
            "ticket_number": ticket_number,
            "journal_entries": journal_entries,
            "count": len(journal_entries)
        }

    except HTTPException:
        raise
    except Exception as e:
        error_msg = f"Failed to list tickets: {str(e)}"
        logging.error(f"{error_msg}\n{traceback.format_exc()}")
        raise HTTPException(
            status_code=500,
            detail=error_msg
        )


@app.get("/tickets/{ticket_number}/info")
async def get_ticket_info(ticket_number: str):
    """
    Get basic ticket information (sys_id, state, etc.)
    """
    if not servicenow_client:
        raise HTTPException(
            status_code=503,
            detail="ServiceNow client not available"
        )

    try:
        sys_id = servicenow_client.get_case_sys_id(ticket_number)

        if not sys_id:
            raise HTTPException(status_code=404, detail="Ticket not found")

        # Get ticket details
        tickets = servicenow_client.get_ticket_numbers(
            query=f"number={ticket_number}",
            limit=1,
            fields=['number', 'sys_id', 'state', 'category', 'sys_created_on', 'short_description']
        )

        if tickets:
            return tickets[0]
        else:
            return {"number": ticket_number, "sys_id": sys_id}

    except HTTPException:
        raise
    except Exception as e:
        error_msg = f"Failed to list tickets: {str(e)}"
        logging.error(f"{error_msg}\n{traceback.format_exc()}")
        raise HTTPException(
            status_code=500,
            detail=error_msg
        )


@app.put("/cases/flt-work-notes", response_model=UpdateCaseFltWorkNotesOutput)
async def update_case_flt_work_notes_endpoint(request: UpdateCaseFltWorkNotesInput):
    """
    Render the FLT template with the provided contact number and update the
    target ServiceNow case work notes using the table API PUT method.

    This uses the existing ServiceNow credentials:
    - SERVICENOW_URL
    - SERVICENOW_USERNAME
    - SERVICENOW_PASSWORD
    """
    try:
        logging.debug(
            "Received /cases/flt-work-notes request: sysid=%s contact_number_length=%d",
            request.sysid,
            len(request.contact_number.strip()) if request.contact_number else 0,
        )
        return await update_case_flt_work_notes(request.sysid, request.contact_number)
    except ValueError as e:
        logging.error(
            "Validation error in /cases/flt-work-notes: sysid=%s error=%s",
            request.sysid,
            str(e),
        )
        raise HTTPException(status_code=400, detail=str(e))
    except FileNotFoundError as e:
        logging.error(str(e))
        raise HTTPException(status_code=500, detail=str(e))
    except RuntimeError as e:
        logging.error(
            "Runtime error in /cases/flt-work-notes: sysid=%s error=%s",
            request.sysid,
            str(e),
        )
        raise HTTPException(status_code=503, detail=str(e))
    except ServiceNowAPIError as e:
        logging.error(
            "ServiceNow error in /cases/flt-work-notes: sysid=%s status_code=%s detail=%s",
            request.sysid,
            e.status_code,
            e.to_response_detail(),
        )
        raise HTTPException(
            status_code=e.status_code,
            detail=e.to_response_detail(),
        )
    except Exception as e:
        error_msg = f"Unexpected error while updating FLT work notes for sysid {request.sysid}: {str(e)}"
        logging.error(f"{error_msg}\n{traceback.format_exc()}")
        raise HTTPException(
            status_code=500,
            detail="An unexpected error occurred while updating FLT work notes. Please check the server logs for details."
        )


@app.post("/cases/update", response_model=Dict[str, Any])
async def update_case(request: UpdateCaseRequest):
    """
    Update a case with comments using the external ServiceNow integration API.

    The comments field is an FLT template_name. The server resolves it from
    flt_template.json and sends template_content to ServiceNow along with
    caseNumber and optional state.

    Required environment variables:
    - SERVICENOW_URL: Base ServiceNow URL (e.g., https://sifytesttemp3.service-now.com)
      OR UPDATE_CASE_API_URL: Full API endpoint URL (overrides SERVICENOW_URL if set)
    - UPDATE_CASE_USERNAME: Username for Basic Auth
    - UPDATE_CASE_PASSWORD: Password for Basic Auth

    The API path is: /api/x_sitl_telco_sify/sifyexternalticketintegrationservices/updateCase
    """
    try:
        return await update_case_with_comments(
            request.caseNumber,
            request.comments,
            request.state,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    except httpx.HTTPStatusError as e:
        error_msg = f"ServiceNow API returned error status {e.response.status_code}"
        try:
            error_detail = e.response.json() if e.response.text else "No error details available"
            if isinstance(error_detail, dict):
                error_msg = f"{error_msg}: {error_detail.get('error', {}).get('message', str(error_detail))}"
            else:
                error_msg = f"{error_msg}: {e.response.text[:500]}"
        except Exception:
            error_msg = f"{error_msg}: {e.response.text[:500] if e.response.text else 'No response body'}"

        logging.error(f"ServiceNow API error for case {request.caseNumber}: {error_msg}\n{traceback.format_exc()}")
        raise HTTPException(
            status_code=e.response.status_code,
            detail=f"Failed to update case {request.caseNumber} via ServiceNow API. {error_msg}"
        )
    except httpx.RequestError as e:
        error_msg = f"Failed to connect to ServiceNow API: {str(e)}"
        logging.error(f"Connection error for case {request.caseNumber}: {error_msg}\n{traceback.format_exc()}")
        raise HTTPException(
            status_code=503,
            detail=f"Unable to connect to ServiceNow API to update case {request.caseNumber}. Please check network connectivity and API endpoint configuration."
        )
    except HTTPException:
        raise
    except Exception as e:
        error_msg = f"Unexpected error while updating case {request.caseNumber}: {str(e)}"
        logging.error(f"{error_msg}\n{traceback.format_exc()}")
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred while updating case {request.caseNumber}. Please check the server logs for details."
        )


@app.get("/templates", response_model=ListWorknoteTemplatesOutput)
async def list_worknote_templates_endpoint():
    """List available work-note template names."""
    return {
        "success": True,
        "templates": list_worknote_template_names(),
    }


@app.post("/populate-and-update", response_model=PopulateAndUpdateOutput)
async def populate_and_update_endpoint(request: PopulateAndUpdateInput):
    """
    Populate a work-note template with ticket fields and update a ServiceNow task.

    Uses the dedicated work-note ServiceNow credentials and table API PATCH
    against WORKNOTE_SERVICENOW_TASK_TABLE (default: x_sitl_goinfinit_sify_task).
    """
    try:
        return await populate_and_update_ticket(
            request.ticket_sys_id,
            request.template_name,
            request.ticket_state,
            request.blocklist_group_name,
            request.no_of_indicators_recieved,
            request.blocking_action_result,
            request.skipped_ips or "",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except ServiceNowAPIError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.to_response_detail(),
        )
    except Exception as exc:
        error_msg = (
            f"Unexpected error while updating task {request.ticket_sys_id}: {str(exc)}"
        )
        logging.error(f"{error_msg}\n{traceback.format_exc()}")
        raise HTTPException(
            status_code=500,
            detail="An unexpected error occurred while updating the task. Please check the server logs for details.",
        )


def main():
    """Run the MCP server"""
    # Configure logging to debug level
    logging.basicConfig(
        level=logging.DEBUG,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
    
    # Set uvicorn and fastapi loggers to debug
    logging.getLogger("uvicorn").setLevel(logging.DEBUG)
    logging.getLogger("uvicorn.access").setLevel(logging.DEBUG)
    logging.getLogger("uvicorn.error").setLevel(logging.DEBUG)
    logging.getLogger("fastapi").setLevel(logging.DEBUG)
    
    port = int(os.getenv('MCP_SERVER_PORT', '8050'))
    host = os.getenv('MCP_SERVER_HOST', '0.0.0.0')
    
    print(f"Starting MCP Server on {host}:{port}")
    print(f"Set MCP_SERVER_PORT and MCP_SERVER_HOST environment variables to customize")
    print(f"Debug logging enabled")
    
    # Get root path from environment (for ingress prefix support)
    root_path = os.getenv("ROOT_PATH", "")
    
    # Use com.sify package module for uvicorn
    app_module = "com.sify.mcp_server:app"
    
    # server_app is the combined top-level ASGI app (MCP + REST)
    # It is defined at module level so we can pass the object directly to uvicorn
    # Configure proxy headers for Kubernetes/ingress environments
    forwarded_allow_ips = os.getenv("FORWARDED_ALLOW_IPS", "*").split(",") if os.getenv("FORWARDED_ALLOW_IPS") else None
    
    uvicorn.run(
        server_app,
        host=host,
        port=port,
        log_level="debug",
        proxy_headers=True,  # Enable proxy header processing
        forwarded_allow_ips=forwarded_allow_ips,  # Allow forwarded headers from any IP (or configure specific IPs)
        root_path=root_path if root_path else None  # Support ingress path prefixes
    )


if __name__ == "__main__":
    main()