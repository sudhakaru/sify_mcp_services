# API Schema Documentation

This document describes the input and output schemas for the Journal Template Extraction Service.

## Overview

The service provides schemas for:
1. **Input Schemas**: Request formats for API endpoints
2. **Output Schemas**: Response formats from API endpoints
3. **Template Schemas**: Variable mappings for each template type

## API Endpoints

### 1. Get Schema Information

#### Get All Schemas
```
GET /schemas
```
Returns complete schema reference including input, output, and template schemas.

#### Get Input Schemas
```
GET /schemas/input
```
Returns JSON Schema definitions for all input models.

#### Get Output Schemas
```
GET /schemas/output
```
Returns JSON Schema definitions for all output models.

#### Get All Template Schemas
```
GET /schemas/templates
```
Returns all template variable schemas.

#### Get Specific Template Schema
```
GET /schemas/templates/{template_id}
```
Example: `GET /schemas/templates/TMPL_089`

---

## Input Schemas

### GetJournalEntries Input

**Endpoint**: `POST /getJournalEntries`

**Request Body**:
```json
{
  "case_number": "CS4539394M",
  "command": "WirelessSnmpDetails-AP",
  "use_servicenow": true,
  "output_file": "/path/to/output.json"
}
```

**Fields**:
- `case_number` (string, required): Case number (e.g., CS4539394M)
- `command` (string, required): Command to filter by. Examples:
  - `"ping vrf"`
  - `"WirelessSnmpDetails-AP"`
  - `"WirelessSnmpDetails SU"`
  - `"ap_status via SNMP"`
  - `"su_status via SNMP"`
  - `"lm_status"`
- `use_servicenow` (boolean, optional): Use ServiceNow API (default: true)
- `output_file` (string, optional): Path to save output JSON file

---

## Output Schemas

### GetJournalEntries Output

**Response Structure**:
```json
{
  "Case_Number": "CS4539394M",
  "command": "WirelessSnmpDetails-AP",
  "status": "success",
  "entries_count": 1,
  "entries": [
    {
      "command": "WirelessSnmpDetails-AP",
      "template_id": "TMPL_089",
      "pattern": "Executed WirelessSnmpDetails-AP on device {device}",
      "Case_Number": "CS4539394M",
      "element": "work_notes",
      "sys_created_on": "08/05/2025 01:34:01 PM",
      "sys_created_by": "ADMIN 415472",
      "value": "Full journal entry text...",
      "variables": {
        "device": "N/A",
        "device_type": "AP",
        "ethernet_status": "up",
        "speed": "100Mbps",
        "duplex": "full",
        "duplex_mode": "Forced",
        "cpu_utilization": 19,
        "memory_utilization": 29956,
        "uptime": "2 days, 22 hrs, 11 mins, 41 secs",
        "rssi": -96,
        "snr": -1,
        "number_of_su_association": 6
      },
      "parameters": {
        "ip_addresses": [],
        "vrf": null,
        "interface": null,
        "command_name": "wirelesssnmpdetails",
        "wireless_snmp_details": {
          "device_type": "AP",
          "ethernet_status": "up",
          "speed": "100Mbps",
          "duplex": "full",
          "duplex_mode": "Forced",
          "cpu_utilization": 19,
          "memory_utilization": 29956,
          "uptime": "2 days, 22 hrs, 11 mins, 41 secs",
          "rssi": -96,
          "snr": -1,
          "number_of_su_association": 6
        }
      },
      "failure_status": {
        "status": "success",
        "failure_reason": null,
        "error_messages": []
      }
    }
  ],
  "output_file": "/path/to/output.json"
}
```

**Response Fields**:
- `Case_Number` (string): Case number
- `command` (string): Command filter used
- `status` (string): Status - `"success"`, `"no_match"`, `"not_found"`, or `"error"`
- `entries_count` (integer): Number of matching entries
- `entries` (array): List of journal entries (see JournalEntry schema below)
- `output_file` (string, optional): Path where output was saved
- `output_file_error` (string, optional): Error message if file save failed
- `error` (string, optional): Error message if status is `"error"`
- `message` (string, optional): Informational message if status is `"no_match"`

---

## Journal Entry Schema

Each entry in the `entries` array follows this structure:

### Common Fields

- `command` (string): Cleaned command text
- `template_id` (string, nullable): Matched template ID (e.g., `"TMPL_089"`, `"TMPL_080"`)
- `pattern` (string, nullable): Template pattern that matched
- `Case_Number` (string): Case number
- `element` (string): Journal element type - `"work_notes"` or `"comments"`
- `sys_created_on` (string): Timestamp when entry was created (format: `MM/DD/YYYY HH:MM:SS AM/PM`)
- `sys_created_by` (string): User who created the entry
- `value` (string): Full original journal entry text
- `variables` (object): Extracted template variables (varies by template)
- `parameters` (object): Extracted command parameters (see CommandParameters schema)
- `success_rate` (object, optional): Success rate for ping/connectivity commands (see SuccessRate schema)
- `failure_status` (object, optional): Failure status information (see FailureStatus schema)

### CommandParameters Schema

```json
{
  "ip_addresses": ["192.168.1.1", "10.0.0.1"],
  "vrf": "VRF_NAME",
  "interface": "GigabitEthernet0/0/1",
  "command_name": "ping",
  "wireless_snmp_details": {
    // WirelessSnmpDetails object (see below)
  }
}
```

### SuccessRate Schema

```json
{
  "percent": 100,
  "successful": 5,
  "total": 5,
  "formatted": "100% (5/5)"
}
```

### FailureStatus Schema

```json
{
  "status": "success",
  "failure_reason": null,
  "error_messages": []
}
```

**Status Values**:
- `"success"`: Command executed successfully
- `"failure"`: Command failed
- `"partial"`: Partial success (e.g., some pings failed)
- `"unknown"`: Status could not be determined

### WirelessSnmpDetails Schema

```json
{
  "device_type": "AP",
  "ethernet_status": "up",
  "speed": "100Mbps",
  "duplex": "full",
  "duplex_mode": "Forced",
  "cpu_utilization": 19,
  "memory_utilization": 29956,
  "uptime": "2 days, 22 hrs, 11 mins, 41 secs",
  "rssi": -96,
  "snr": -1,
  "number_of_su_association": 6
}
```

---

## Template-Specific Variable Mappings

### TMPL_089 - WirelessSnmpDetails-AP

**Pattern**: `Executed WirelessSnmpDetails-AP on device {device}`

**Variables**:
- `device`: Always `"N/A"` for WirelessSnmpDetails
- `device_type`: Always `"AP"`
- `ethernet_status`: `"up"` or `"down"`
- `speed`: Link speed (e.g., `"100Mbps"`)
- `duplex`: `"full"` or `"half"`
- `duplex_mode`: `"Forced"` or `"Negotiated"`
- `cpu_utilization`: CPU percentage (integer)
- `memory_utilization`: Memory in KB (integer)
- `uptime`: Uptime string
- `rssi`: RSSI value (integer)
- `snr`: SNR value (integer)
- `number_of_su_association`: Number of SU associations (integer)

**Parameters**: `wireless_snmp_details`

**Optional Fields**: `failure_status`

---

### TMPL_090 - WirelessSnmpDetails-SU

**Pattern**: `Executed WirelessSnmpDetails-SU on device {device}`

**Variables**: Same as TMPL_089, but `device_type` is always `"SU"`

---

### TMPL_080 - Ping with VRF

**Pattern**: `Executed ping vrf {command_type} on device {device}`

**Variables**:
- `command_type`: VRF name and IP address
- `device`: Device hostname

**Parameters**: `ip_addresses`, `vrf`, `command_name`

**Optional Fields**: `success_rate`, `failure_status`

---

### TMPL_081 - Ping without VRF

**Pattern**: `Executed ping {command_type} on device {device}`

**Variables**:
- `command_type`: IP address or hostname
- `device`: Device hostname

**Parameters**: `ip_addresses`, `command_name`

**Optional Fields**: `success_rate`, `failure_status`

---

### TMPL_082 - Show IP Route with VRF

**Pattern**: `Executed show ip route vrf {command_type} on device {device}`

**Variables**:
- `command_type`: VRF name and IP address
- `device`: Device hostname

**Parameters**: `ip_addresses`, `vrf`, `command_name`

---

### TMPL_083 - Show IP Route without VRF

**Pattern**: `Executed show ip route {command_type} on device {device}`

**Variables**:
- `command_type`: IP address or network
- `device`: Device hostname

**Parameters**: `ip_addresses`, `command_name`

---

### TMPL_084 - Show IP BGP VPNv4 with VRF

**Pattern**: `Executed show ip bgp vpnv4 vrf {command_type} on device {device}`

**Variables**:
- `command_type`: VRF name and neighbor IP
- `device`: Device hostname

**Parameters**: `ip_addresses`, `vrf`, `command_name`

---

### TMPL_085 - Show IP BGP VPNv4 without VRF

**Pattern**: `Executed show ip bgp vpnv4 {command_type} on device {device}`

**Variables**:
- `command_type`: BGP command details
- `device`: Device hostname

**Parameters**: `ip_addresses`, `command_name`

---

### TMPL_086 - Show Interface

**Pattern**: `Executed show interface {command_type} on device {device}`

**Variables**:
- `command_type`: Interface name
- `device`: Device hostname

**Parameters**: `interface`, `ip_addresses`, `command_name`

**Optional Fields**: `failure_status`

---

### TMPL_087 - Show ARP with VRF

**Pattern**: `Executed show arp vrf {command_type} on device {device}`

**Variables**:
- `command_type`: VRF name and interface
- `device`: Device hostname

**Parameters**: `ip_addresses`, `vrf`, `interface`, `command_name`

---

### TMPL_088 - Show ARP without VRF

**Pattern**: `Executed show arp {command_type} on device {device}`

**Variables**:
- `command_type`: Interface name
- `device`: Device hostname

**Parameters**: `ip_addresses`, `interface`, `command_name`

---

### TMPL_091 - WirelessSnmpDetails-Failed-AP

**Pattern**: `Executed WirelessSnmpDetails-Failed-AP on device {device}`

**Variables**:
- `device`: Always `"N/A"`
- `device_type`: Always `"F"` (Failed)

**Parameters**: `wireless_snmp_details`

**Optional Fields**: `failure_status`

---

### TMPL_092 - WirelessSnmpDetails-Failed-SU

**Pattern**: `Executed WirelessSnmpDetails-Failed-SU on device {device}`

**Variables**:
- `device`: Always `"N/A"`
- `device_type`: Always `"F"` (Failed)

**Parameters**: `wireless_snmp_details`

**Optional Fields**: `failure_status`

---

### TMPL_093 - Show BGP VPNv4 Unicast Summary

**Pattern**: `Executed sh bgp vpnv4 unicast vrf {command_type} on device {device}`

**Variables**:
- `command_type`: VRF name
- `device`: Device hostname

**Parameters**: `vrf`, `ip_addresses`, `command_name`

---

### TMPL_094 - WAN PE Ping Output

**Pattern**: `Executed Wan Pe Ping Output on device {device}`

**Variables**:
- `device`: Device hostname

**Parameters**: `ip_addresses`, `vrf`, `command_name`

**Optional Fields**: `success_rate`, `failure_status`

---

### TMPL_095 - WirelessSnmpDetails AP (space-separated)

**Pattern**: `Executed WirelessSnmpDetails AP on device {device}`

**Variables**: Same as TMPL_089

---

### TMPL_096 - WirelessSnmpDetails SU (space-separated)

**Pattern**: `Executed WirelessSnmpDetails SU on device {device}`

**Variables**: Same as TMPL_090

---

### TMPL_099 - WirelessSnmpDetails-LM (Link Manager)

**Pattern**: `Executed WirelessSnmpDetails-LM on device {device}`

**Variables**: Same as TMPL_089, but `device_type` is always `"LM"`

---

## Usage Examples

### Example 1: Get WirelessSnmpDetails-AP Entries

**Request**:
```bash
curl -X POST "http://localhost:8050/getJournalEntries" \
  -H "Content-Type: application/json" \
  -d '{
    "case_number": "CS4539394M",
    "command": "WirelessSnmpDetails-AP",
    "use_servicenow": true,
    "output_file": "/tmp/output.json"
  }'
```

**Response**: See GetJournalEntries Output schema above.

### Example 2: Get Ping Entries

**Request**:
```bash
curl -X POST "http://localhost:8050/getJournalEntries" \
  -H "Content-Type: application/json" \
  -d '{
    "case_number": "CS4539394M",
    "command": "ping vrf",
    "use_servicenow": true
  }'
```

### Example 3: Get Template Schema

**Request**:
```bash
curl "http://localhost:8050/schemas/templates/TMPL_089"
```

**Response**:
```json
{
  "template_id": "TMPL_089",
  "schema": {
    "description": "WirelessSnmpDetails-AP",
    "pattern": "Executed WirelessSnmpDetails-AP on device {device}",
    "variables": {
      "device": "string - Always 'N/A' for WirelessSnmpDetails",
      "device_type": "string - Always 'AP'",
      ...
    },
    "parameters": ["wireless_snmp_details"],
    "optional_fields": ["failure_status"]
  }
}
```

---

## Integration Guide

### For External Systems

1. **Fetch Schemas**: Call `GET /schemas` to get complete schema reference
2. **Validate Input**: Use input schemas to validate requests before sending
3. **Parse Output**: Use output schemas to parse and validate responses
4. **Handle Templates**: Use template schemas to understand variable mappings for each template type

### Schema Validation

The service uses Pydantic models for validation. External systems can:
- Use the JSON Schema definitions from `/schemas/input` and `/schemas/output` endpoints
- Validate requests/responses using any JSON Schema validator
- Understand expected fields and types for each template

### Error Handling

Always check the `status` field in responses:
- `"success"`: Request succeeded, check `entries` array
- `"no_match"`: No entries matched the command filter
- `"not_found"`: Case number not found
- `"error"`: Error occurred, check `error` field for details

---

## Notes

- All timestamps are in format: `MM/DD/YYYY HH:MM:SS AM/PM`
- Device names in WirelessSnmpDetails entries are always `"N/A"`
- Empty arrays (`[]`) and `null` values are valid and indicate no data found
- `failure_status` is optional and may not be present for all entries
- `success_rate` is only present for ping/connectivity commands

