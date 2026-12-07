"""ServiceNow external case integration API helpers."""

import base64
import os
from typing import Any, Dict, Optional

import httpx

GET_CASE_DETAILS_API_PATH = (
    "/api/x_sitl_telco_sify/sifyexternalticketintegrationservices/getCaseDetails"
)
UPDATE_CASE_API_PATH = (
    "/api/x_sitl_telco_sify/sifyexternalticketintegrationservices/updateCase"
)

GET_CASE_DETAILS_API_URL_ENV = "GET_CASE_DETAILS_API_URL"
UPDATE_CASE_API_URL_ENV = "UPDATE_CASE_API_URL"
SERVICENOW_URL_ENV = "SERVICENOW_URL"
UPDATE_CASE_USERNAME_ENV = "UPDATE_CASE_USERNAME"
UPDATE_CASE_PASSWORD_ENV = "UPDATE_CASE_PASSWORD"


def get_update_case_api_url() -> str:
    """Resolve the updateCase integration API URL."""
    override = os.getenv(UPDATE_CASE_API_URL_ENV)
    if override:
        return override.rstrip("/")

    base_url = os.getenv(SERVICENOW_URL_ENV)
    if not base_url:
        raise RuntimeError(
            f"Either {SERVICENOW_URL_ENV} or {UPDATE_CASE_API_URL_ENV} environment variable is required."
        )
    return f"{base_url.rstrip('/')}{UPDATE_CASE_API_PATH}"


def get_case_details_api_url() -> str:
    """Resolve the getCaseDetails integration API URL."""
    override = os.getenv(GET_CASE_DETAILS_API_URL_ENV)
    if override:
        return override.rstrip("/")

    base_url = os.getenv(SERVICENOW_URL_ENV)
    if not base_url:
        raise RuntimeError(
            f"Either {SERVICENOW_URL_ENV} or {GET_CASE_DETAILS_API_URL_ENV} environment variable is required."
        )
    return f"{base_url.rstrip('/')}{GET_CASE_DETAILS_API_PATH}"


def build_update_case_auth_headers() -> Dict[str, str]:
    """Build Basic Auth headers for external case integration APIs."""
    username = os.getenv(UPDATE_CASE_USERNAME_ENV)
    password = os.getenv(UPDATE_CASE_PASSWORD_ENV)
    if not username or not password:
        raise RuntimeError(
            f"{UPDATE_CASE_USERNAME_ENV} and {UPDATE_CASE_PASSWORD_ENV} environment variables are required."
        )

    encoded = base64.b64encode(f"{username}:{password}".encode()).decode()
    return {
        "Authorization": f"Basic {encoded}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def extract_case_sys_created_on(response_data: Dict[str, Any], case_number: str) -> Optional[str]:
    """Extract sys_created_on for a case from getCaseDetails response payloads."""
    if not isinstance(response_data, dict):
        return None

    result = response_data.get("result", response_data)
    if not isinstance(result, dict):
        return None

    direct = result.get("sys_created_on") or result.get("sysCreatedOn")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()

    case_details = result.get("caseDetails") or result.get("case_details")
    if isinstance(case_details, dict):
        number = case_details.get("number") or case_details.get("caseNumber")
        if not number or number == case_number:
            value = case_details.get("sys_created_on") or case_details.get("sysCreatedOn")
            if isinstance(value, str) and value.strip():
                return value.strip()

    if isinstance(case_details, list):
        for case in case_details:
            if not isinstance(case, dict):
                continue
            number = case.get("number") or case.get("caseNumber")
            if number == case_number:
                value = case.get("sys_created_on") or case.get("sysCreatedOn")
                if isinstance(value, str) and value.strip():
                    return value.strip()

        if case_details:
            first = case_details[0]
            if isinstance(first, dict):
                value = first.get("sys_created_on") or first.get("sysCreatedOn")
                if isinstance(value, str) and value.strip():
                    return value.strip()

    return None


async def fetch_case_details(case_number: str) -> Dict[str, Any]:
    """Call getCaseDetails and return the parsed JSON response."""
    api_url = get_case_details_api_url()
    headers = build_update_case_auth_headers()
    payload = {"caseNumber": case_number}

    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(api_url, json=payload, headers=headers)
        response.raise_for_status()
        return response.json()


async def update_case_via_integration(
    case_number: str,
    comments: str,
    state: Optional[str] = None,
    *,
    resolve_flt_template: bool = True,
) -> Dict[str, Any]:
    """Update a case through the external updateCase integration API."""
    try:
        from flt_templates import build_update_case_payload
    except ImportError:
        from com.sify.flt_templates import build_update_case_payload

    if resolve_flt_template:
        payload = build_update_case_payload(case_number, comments, state)
    else:
        payload = {
            "caseNumber": case_number,
            "comments": comments,
        }
        if state is not None and str(state).strip():
            payload["state"] = str(state).strip()
    if len(payload["comments"]) > 4000:
        raise ValueError("Resolved comments must not exceed 4000 characters.")

    api_url = get_update_case_api_url()
    headers = build_update_case_auth_headers()

    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(api_url, json=payload, headers=headers)
        response.raise_for_status()
        try:
            result = response.json()
        except ValueError as exc:
            raise ValueError(
                f"Invalid JSON response from ServiceNow API for case {case_number}"
            ) from exc

    if isinstance(result, dict) and "result" in result:
        result_data = result["result"]
        return {
            "status": result_data.get("status", "unknown"),
            "error": result_data.get("error", True),
            "correlationid": result_data.get("correlationid"),
            "number": result_data.get("number"),
            "sys_id": result_data.get("sys_id"),
            "message": result_data.get("message"),
        }
    return result
