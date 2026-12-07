"""
Input and Output Schemas for Journal Template Extraction Service

This module defines the input and output schemas for external API integration.
"""
from typing import Optional, Dict, List, Any, Union
from pydantic import BaseModel, Field


# ============================================================================
# INPUT SCHEMAS
# ============================================================================

class GetJournalEntriesInput(BaseModel):
    """
    Input schema for getJournalEntries endpoint

    Example:
        {
            "case_number": "CS4539394M",
            "command": "WirelessSnmpDetails-AP",
            "use_servicenow": true,
            "output_file": "/path/to/output.json"
        }
    """
    case_number: str = Field(..., description="Case number (e.g., CS4539394M)")
    command: str = Field(...,
                         description="Command to filter by. Examples: 'ping vrf', 'WirelessSnmpDetails-AP', 'WirelessSnmpDetails SU', 'ap_status via SNMP'")
    use_servicenow: bool = Field(True, description="Use ServiceNow API (default: True)")
    output_file: Optional[str] = Field(None, description="Optional output file path")


class ExtractTemplatesInput(BaseModel):
    """
    Input schema for extract endpoint

    Example:
        {
            "ticket_number": "CS4539394M",
            "use_servicenow": true,
            "output_file": "/path/to/output.json"
        }
    """
    ticket_number: str = Field(..., description="ServiceNow ticket number")
    templates_file: Optional[str] = Field(None, description="Path to templates file (optional)")
    output_file: Optional[str] = Field(None, description="Output file path (optional)")
    use_servicenow: bool = Field(True, description="Use ServiceNow API (default: True)")


class UpdateCaseFltWorkNotesInput(BaseModel):
    """
    Input schema for FLT work notes update endpoint.

    Example:
        {
            "sysid": "39f038a4470447504bf2865b416d4304",
            "contact_number": "9876543210"
        }
    """
    sysid: str = Field(..., description="ServiceNow case sys_id")
    contact_number: str = Field(..., description="Contact number to inject into the FLT template")


class PopulateAndUpdateInput(BaseModel):
    """
    Input schema for populate-and-update work-note endpoint.

    Example:
        {
            "ticket_sys_id": "abc123def456",
            "template_name": "update_success_worknotes",
            "ticket_state": "3",
            "blocklist_group_name": "malicious-indicators",
            "no_of_indicators_recieved": "5",
            "skipped_ips": "10.0.0.1",
            "blocking_action_result": "3 indicators blocked"
        }
    """
    ticket_sys_id: str = Field(..., description="ServiceNow task sys_id")
    template_name: str = Field(..., description="Work-note template name")
    ticket_state: str = Field(..., description="ServiceNow task state value")
    blocklist_group_name: str = Field(..., description="Resolved blocklist group name")
    no_of_indicators_recieved: str = Field(
        ...,
        description="Total number of indicators received",
    )
    skipped_ips: Optional[str] = Field(
        default="",
        description="IPs skipped because address objects already exist",
    )
    blocking_action_result: str = Field(
        ...,
        description="Result of the blocklist update action",
    )


class ListWorknoteTemplatesOutput(BaseModel):
    """Output schema for listing available work-note templates."""
    success: bool = Field(True, description="Whether the request succeeded")
    templates: List[str] = Field(..., description="Available work-note template names")


class PopulateAndUpdateOutput(BaseModel):
    """Output schema for populate-and-update work-note endpoint."""
    success: bool = Field(..., description="Whether the update succeeded")
    message: str = Field(..., description="Human-readable result message")
    ticket_sys_id: str = Field(..., description="Updated task sys_id")
    template_name: str = Field(..., description="Template used for the update")
    work_notes: str = Field(..., description="Rendered work notes sent to ServiceNow")
    result: Dict[str, Any] = Field(..., description="Raw ServiceNow table API response")


# ============================================================================
# OUTPUT SCHEMAS - Common Structures
# ============================================================================

class SuccessRate(BaseModel):
    """Success rate information for ping/connectivity commands"""
    percent: int = Field(..., description="Success percentage (0-100)")
    successful: int = Field(..., description="Number of successful attempts")
    total: int = Field(..., description="Total number of attempts")
    formatted: str = Field(..., description="Formatted string (e.g., '100% (5/5)')")


class FailureStatus(BaseModel):
    """Failure status information"""
    status: str = Field(..., description="Status: 'success', 'failure', 'partial', or 'unknown'")
    failure_reason: Optional[str] = Field(None, description="Reason for failure if applicable")
    error_messages: List[str] = Field(default_factory=list, description="List of error messages")


class WirelessSnmpDetails(BaseModel):
    """Wireless SNMP details extracted from WirelessSnmpDetails commands"""
    device_type: str = Field(..., description="Device type: 'AP', 'SU', 'LM', or 'F' (Failed)")
    ethernet_status: Optional[str] = Field(None, description="Ethernet link status: 'up' or 'down'")
    speed: Optional[str] = Field(None, description="Link speed (e.g., '100Mbps')")
    duplex: Optional[str] = Field(None, description="Duplex mode: 'full' or 'half'")
    duplex_mode: Optional[str] = Field(None, description="Duplex mode type: 'Forced' or 'Negotiated'")
    cpu_utilization: Optional[int] = Field(None, description="CPU utilization percentage")
    memory_utilization: Optional[int] = Field(None, description="Memory utilization in KB")
    uptime: Optional[str] = Field(None, description="Device uptime string")
    rssi: Optional[int] = Field(None, description="RSSI value (signal strength)")
    snr: Optional[int] = Field(None, description="SNR value (signal-to-noise ratio)")
    number_of_su_association: Optional[int] = Field(None, description="Number of SU associations")


class CommandParameters(BaseModel):
    """Command parameters extracted from journal entries"""
    ip_addresses: List[str] = Field(default_factory=list, description="List of IP addresses found")
    vrf: Optional[str] = Field(None, description="VRF name if found")
    interface: Optional[str] = Field(None, description="Interface name if found")
    command_name: Optional[str] = Field(None, description="Base command name (ping, show, etc.)")
    wireless_snmp_details: Optional[WirelessSnmpDetails] = Field(None,
                                                                 description="Wireless SNMP details if applicable")


class TemplateVariables(BaseModel):
    """Template variables extracted from journal entries - varies by template"""
    # Common variables
    device: Optional[str] = Field(None, description="Device name/hostname")
    command_type: Optional[str] = Field(None, description="Command type/name")

    # WirelessSnmpDetails variables (TMPL_089, TMPL_090, TMPL_095, TMPL_096, TMPL_099)
    device_type: Optional[str] = Field(None, description="Device type: AP, SU, LM, or F")
    ethernet_status: Optional[str] = Field(None, description="Ethernet status: up or down")
    speed: Optional[str] = Field(None, description="Link speed")
    duplex: Optional[str] = Field(None, description="Duplex mode")
    duplex_mode: Optional[str] = Field(None, description="Duplex mode type")
    cpu_utilization: Optional[int] = Field(None, description="CPU utilization")
    memory_utilization: Optional[int] = Field(None, description="Memory utilization")
    uptime: Optional[str] = Field(None, description="Uptime string")
    rssi: Optional[int] = Field(None, description="RSSI value")
    snr: Optional[int] = Field(None, description="SNR value")
    number_of_su_association: Optional[int] = Field(None, description="Number of SU associations")

    # Ping command variables (TMPL_080, TMPL_081)
    # Note: IP addresses and VRF are in parameters, not variables

    # Show command variables (TMPL_082-TMPL_088)
    # Note: Interface names and IPs are in parameters

    # Additional fields can be added as needed
    # This is a flexible schema that accommodates all template types


class JournalEntry(BaseModel):
    """Single journal entry with template match"""
    command: str = Field(..., description="Cleaned command text")
    template_id: Optional[str] = Field(None, description="Matched template ID (e.g., TMPL_089, TMPL_080)")
    pattern: Optional[str] = Field(None, description="Template pattern that matched")
    Case_Number: str = Field(..., description="Case number")
    element: str = Field(..., description="Journal element type: 'work_notes' or 'comments'")
    sys_created_on: str = Field(..., description="Timestamp when entry was created (format: MM/DD/YYYY HH:MM:SS AM/PM)")
    sys_created_by: str = Field(..., description="User who created the entry")
    value: str = Field(..., description="Full original journal entry text")
    variables: Dict[str, Any] = Field(default_factory=dict,
                                      description="Extracted template variables (varies by template)")
    parameters: CommandParameters = Field(..., description="Extracted command parameters")
    success_rate: Optional[SuccessRate] = Field(None, description="Success rate for ping/connectivity commands")
    failure_status: Optional[FailureStatus] = Field(None, description="Failure status information")


class GetJournalEntriesOutput(BaseModel):
    """Output schema for getJournalEntries endpoint"""
    Case_Number: str = Field(..., description="Case number")
    command: str = Field(..., description="Command filter used")
    status: str = Field(..., description="Status: 'success', 'no_match', 'not_found', or 'error'")
    entries_count: int = Field(..., description="Number of matching entries found")
    entries: List[JournalEntry] = Field(..., description="List of matching journal entries")
    output_file: Optional[str] = Field(None, description="Path where output was saved")
    output_file_error: Optional[str] = Field(None, description="Error message if file save failed")
    error: Optional[str] = Field(None, description="Error message if status is 'error'")
    message: Optional[str] = Field(None, description="Informational message if status is 'no_match'")


class ExtractTemplatesOutput(BaseModel):
    """Output schema for extract endpoint"""
    Case_Number: str = Field(..., description="Case number")
    status: str = Field(..., description="Status: 'success', 'not_found', or 'error'")
    commands: List[JournalEntry] = Field(default_factory=list, description="List of extracted commands with templates")
    output_file: Optional[str] = Field(None, description="Path where output was saved")
    error: Optional[str] = Field(None, description="Error message if status is 'error'")


class UpdateCaseFltWorkNotesOutput(BaseModel):
    """Output schema for FLT work notes update endpoint"""
    result: Dict[str, Any] = Field(
        ...,
        description="Raw ServiceNow table API response for the updated case record",
    )


# ============================================================================
# TEMPLATE-SPECIFIC VARIABLE MAPPINGS
# ============================================================================

TEMPLATE_VARIABLE_SCHEMAS = {
    "TMPL_080": {
        "description": "Ping command with VRF",
        "pattern": "Executed ping vrf {command_type} on device {device}",
        "variables": {
            "command_type": "string - VRF name and IP address",
            "device": "string - Device hostname"
        },
        "parameters": ["ip_addresses", "vrf", "command_name"],
        "optional_fields": ["success_rate", "failure_status"]
    },
    "TMPL_081": {
        "description": "Ping command without VRF",
        "pattern": "Executed ping {command_type} on device {device}",
        "variables": {
            "command_type": "string - IP address or hostname",
            "device": "string - Device hostname"
        },
        "parameters": ["ip_addresses", "command_name"],
        "optional_fields": ["success_rate", "failure_status"]
    },
    "TMPL_082": {
        "description": "Show IP route with VRF",
        "pattern": "Executed show ip route vrf {command_type} on device {device}",
        "variables": {
            "command_type": "string - VRF name and IP address",
            "device": "string - Device hostname"
        },
        "parameters": ["ip_addresses", "vrf", "command_name"]
    },
    "TMPL_083": {
        "description": "Show IP route without VRF",
        "pattern": "Executed show ip route {command_type} on device {device}",
        "variables": {
            "command_type": "string - IP address or network",
            "device": "string - Device hostname"
        },
        "parameters": ["ip_addresses", "command_name"]
    },
    "TMPL_084": {
        "description": "Show IP BGP VPNv4 with VRF",
        "pattern": "Executed show ip bgp vpnv4 vrf {command_type} on device {device}",
        "variables": {
            "command_type": "string - VRF name and neighbor IP",
            "device": "string - Device hostname"
        },
        "parameters": ["ip_addresses", "vrf", "command_name"]
    },
    "TMPL_085": {
        "description": "Show IP BGP VPNv4 without VRF",
        "pattern": "Executed show ip bgp vpnv4 {command_type} on device {device}",
        "variables": {
            "command_type": "string - BGP command details",
            "device": "string - Device hostname"
        },
        "parameters": ["ip_addresses", "command_name"]
    },
    "TMPL_086": {
        "description": "Show interface",
        "pattern": "Executed show interface {command_type} on device {device}",
        "variables": {
            "command_type": "string - Interface name",
            "device": "string - Device hostname"
        },
        "parameters": ["interface", "ip_addresses", "command_name"],
        "optional_fields": ["failure_status"]
    },
    "TMPL_087": {
        "description": "Show ARP with VRF",
        "pattern": "Executed show arp vrf {command_type} on device {device}",
        "variables": {
            "command_type": "string - VRF name and interface",
            "device": "string - Device hostname"
        },
        "parameters": ["ip_addresses", "vrf", "interface", "command_name"]
    },
    "TMPL_088": {
        "description": "Show ARP without VRF",
        "pattern": "Executed show arp {command_type} on device {device}",
        "variables": {
            "command_type": "string - Interface name",
            "device": "string - Device hostname"
        },
        "parameters": ["ip_addresses", "interface", "command_name"]
    },
    "TMPL_089": {
        "description": "WirelessSnmpDetails-AP",
        "pattern": "Executed WirelessSnmpDetails-AP on device {device}",
        "variables": {
            "device": "string - Always 'N/A' for WirelessSnmpDetails",
            "device_type": "string - Always 'AP'",
            "ethernet_status": "string - 'up' or 'down'",
            "speed": "string - Link speed (e.g., '100Mbps')",
            "duplex": "string - 'full' or 'half'",
            "duplex_mode": "string - 'Forced' or 'Negotiated'",
            "cpu_utilization": "integer - CPU percentage",
            "memory_utilization": "integer - Memory in KB",
            "uptime": "string - Uptime string",
            "rssi": "integer - RSSI value",
            "snr": "integer - SNR value",
            "number_of_su_association": "integer - Number of SU associations"
        },
        "parameters": ["wireless_snmp_details"],
        "optional_fields": ["failure_status"]
    },
    "TMPL_090": {
        "description": "WirelessSnmpDetails-SU",
        "pattern": "Executed WirelessSnmpDetails-SU on device {device}",
        "variables": {
            "device": "string - Always 'N/A' for WirelessSnmpDetails",
            "device_type": "string - Always 'SU'",
            "ethernet_status": "string - 'up' or 'down'",
            "speed": "string - Link speed (e.g., '100Mbps')",
            "duplex": "string - 'full' or 'half'",
            "duplex_mode": "string - 'Forced' or 'Negotiated'",
            "cpu_utilization": "integer - CPU percentage",
            "memory_utilization": "integer - Memory in KB",
            "uptime": "string - Uptime string",
            "rssi": "integer - RSSI value",
            "snr": "integer - SNR value",
            "number_of_su_association": "integer - Number of SU associations"
        },
        "parameters": ["wireless_snmp_details"],
        "optional_fields": ["failure_status"]
    },
    "TMPL_091": {
        "description": "WirelessSnmpDetails-Failed-AP",
        "pattern": "Executed WirelessSnmpDetails-Failed-AP on device {device}",
        "variables": {
            "device": "string - Always 'N/A'",
            "device_type": "string - Always 'F' (Failed)"
        },
        "parameters": ["wireless_snmp_details"],
        "optional_fields": ["failure_status"]
    },
    "TMPL_092": {
        "description": "WirelessSnmpDetails-Failed-SU",
        "pattern": "Executed WirelessSnmpDetails-Failed-SU on device {device}",
        "variables": {
            "device": "string - Always 'N/A'",
            "device_type": "string - Always 'F' (Failed)"
        },
        "parameters": ["wireless_snmp_details"],
        "optional_fields": ["failure_status"]
    },
    "TMPL_093": {
        "description": "Show BGP VPNv4 unicast summary",
        "pattern": "Executed sh bgp vpnv4 unicast vrf {command_type} on device {device}",
        "variables": {
            "command_type": "string - VRF name",
            "device": "string - Device hostname"
        },
        "parameters": ["vrf", "ip_addresses", "command_name"]
    },
    "TMPL_094": {
        "description": "WAN PE Ping Output",
        "pattern": "Executed Wan Pe Ping Output on device {device}",
        "variables": {
            "device": "string - Device hostname"
        },
        "parameters": ["ip_addresses", "vrf", "command_name"],
        "optional_fields": ["success_rate", "failure_status"]
    },
    "TMPL_095": {
        "description": "WirelessSnmpDetails AP (space-separated)",
        "pattern": "Executed WirelessSnmpDetails AP on device {device}",
        "variables": {
            "device": "string - Always 'N/A'",
            "device_type": "string - Always 'AP'",
            "ethernet_status": "string - 'up' or 'down'",
            "speed": "string - Link speed",
            "duplex": "string - Duplex mode",
            "duplex_mode": "string - Duplex mode type",
            "cpu_utilization": "integer - CPU percentage",
            "memory_utilization": "integer - Memory in KB",
            "uptime": "string - Uptime string",
            "rssi": "integer - RSSI value",
            "snr": "integer - SNR value",
            "number_of_su_association": "integer - Number of SU associations"
        },
        "parameters": ["wireless_snmp_details"],
        "optional_fields": ["failure_status"]
    },
    "TMPL_096": {
        "description": "WirelessSnmpDetails SU (space-separated)",
        "pattern": "Executed WirelessSnmpDetails SU on device {device}",
        "variables": {
            "device": "string - Always 'N/A'",
            "device_type": "string - Always 'SU'",
            "ethernet_status": "string - 'up' or 'down'",
            "speed": "string - Link speed",
            "duplex": "string - Duplex mode",
            "duplex_mode": "string - Duplex mode type",
            "cpu_utilization": "integer - CPU percentage",
            "memory_utilization": "integer - Memory in KB",
            "uptime": "string - Uptime string",
            "rssi": "integer - RSSI value",
            "snr": "integer - SNR value",
            "number_of_su_association": "integer - Number of SU associations"
        },
        "parameters": ["wireless_snmp_details"],
        "optional_fields": ["failure_status"]
    },
    "TMPL_099": {
        "description": "WirelessSnmpDetails-LM (Link Manager)",
        "pattern": "Executed WirelessSnmpDetails-LM on device {device}",
        "variables": {
            "device": "string - Always 'N/A'",
            "device_type": "string - Always 'LM'",
            "ethernet_status": "string - 'up' or 'down'",
            "speed": "string - Link speed",
            "duplex": "string - Duplex mode",
            "duplex_mode": "string - Duplex mode type",
            "cpu_utilization": "integer - CPU percentage",
            "memory_utilization": "integer - Memory in KB",
            "uptime": "string - Uptime string",
            "rssi": "integer - RSSI value",
            "snr": "integer - SNR value",
            "number_of_su_association": "integer - Number of SU associations"
        },
        "parameters": ["wireless_snmp_details"],
        "optional_fields": ["failure_status"]
    }
}


def get_template_schema(template_id: str) -> Optional[Dict[str, Any]]:
    """
    Get schema information for a specific template
    
    Args:
        template_id: Template ID (e.g., 'TMPL_089')
    
    Returns:
        Dictionary with template schema information or None if not found
    """
    return TEMPLATE_VARIABLE_SCHEMAS.get(template_id)


def get_all_template_schemas() -> Dict[str, Dict[str, Any]]:
    """
    Get all template schemas
    
    Returns:
        Dictionary mapping template IDs to their schemas
    """
    return TEMPLATE_VARIABLE_SCHEMAS.copy()

