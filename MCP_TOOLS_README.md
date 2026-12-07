# Sify MCP Services — Tool Reference

This document describes all MCP tools exposed by **sify-mcp-services**. For machine-readable schemas, see [`mcp_manifest.latest.json`](mcp_manifest.latest.json).

## Overview

| Property | Value |
|---|---|
| Transport | Streamable HTTP (MCP 2025-11-25) |
| Endpoint | `POST /mcp` |
| Default port | `8050` |
| Session header | `mcp-session-id` (from `initialize` response) |
| Content-Type | `application/json` |
| Accept | `application/json, text/event-stream` |

### Base URL

Deployed behind a gateway with namespace-scoped routing:

```
http://<GATEWAY_HOST>/<NAMESPACE>/sify-mcp-services/mcp
```

Example:

```
http://172.16.26.120/aizendev/sify-mcp-services/mcp
```

Health check:

```
GET http://<host>/<namespace>/sify-mcp-services/health
```

### MCP session flow

1. **Initialize** — `POST /mcp` with `method: "initialize"`; capture `mcp-session-id` from response headers.
2. **Call tool** — `POST /mcp` with `method: "tools/call"`, session header, and tool arguments.

```bash
BASE="http://172.16.26.120/aizendev/sify-mcp-services"

# Step 1: initialize
curl -i -X POST "${BASE}/mcp" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
      "protocolVersion": "2025-11-25",
      "capabilities": {},
      "clientInfo": { "name": "my-client", "version": "1.0.0" }
    }
  }'

# Step 2: call a tool (replace SESSION_ID)
curl -s -X POST "${BASE}/mcp" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -H "mcp-session-id: <SESSION_ID>" \
  -d '{
    "jsonrpc": "2.0",
    "id": 2,
    "method": "tools/call",
    "params": {
      "name": "get_journal_entries",
      "arguments": {
        "case_number": "CS4539394M",
        "command": "WirelessSnmpDetails-AP"
      }
    }
  }'
```

---

## Environment variables

### Journal / case read tools

| Variable | Used by |
|---|---|
| `SERVICENOW_URL` | `get_journal_entries`, reachability tools |
| `SERVICENOW_USERNAME` | Journal fetch |
| `SERVICENOW_PASSWORD` | Journal fetch |

### External integration APIs (update case)

| Variable | Used by |
|---|---|
| `UPDATE_CASE_USERNAME` | `mcp_update_case` |
| `UPDATE_CASE_PASSWORD` | `mcp_update_case` |
| `UPDATE_CASE_API_URL` | Optional override for updateCase |

Default integration paths (relative to `SERVICENOW_URL`):

- `.../sifyexternalticketintegrationservices/updateCase`

### Work-note task updates

| Variable | Used by |
|---|---|
| `WORKNOTE_SERVICENOW_URL` | `populate_and_update_ticket` |
| `WORKNOTE_SERVICENOW_USERNAME` | `populate_and_update_ticket` |
| `WORKNOTE_SERVICENOW_PASSWORD` | `populate_and_update_ticket` |
| `WORKNOTE_SERVICENOW_TASK_TABLE` | Default: `x_sitl_goinfinit_sify_task` |

### Server

| Variable | Default |
|---|---|
| `MCP_SERVER_HOST` | `0.0.0.0` |
| `MCP_SERVER_PORT` | `8050` |
| `ROOT_PATH` | e.g. `/aizendev/sify-mcp-services` |

---

## Tools summary

| Tool | Read-only | Writes to ServiceNow | Purpose |
|---|---|---|---|
| `get_journal_entries` | Yes | No | Latest journal entry for a case + command |
| `mcp_ap_reachability` | Yes | No | AP Ethernet evaluation + work note |
| `su_reachability` | Yes | No | SU Ethernet/uptime evaluation, buffered uptime comparison + work note |
| `mcp_update_case` | No | Yes | Post FLT template comment via updateCase API |
| `update_case_flt_work_notes` | No | Yes | Render FLT template with contact number; update work notes |
| `populate_and_update_ticket` | No | Yes | Render work-note template; PATCH task record |

---

## 1. `get_journal_entries`

Fetch the **latest** ServiceNow journal entry for a case filtered by command type. Matches entries to known templates and extracts structured variables.

### Input

| Parameter | Required | Type | Description |
|---|---|---|---|
| `case_number` | Yes | string | Case number, e.g. `CS4539394M` |
| `command` | Yes | string | Command filter, e.g. `WirelessSnmpDetails-AP`, `ping vrf` |
| `use_servicenow` | No | boolean | Default `true` |

### Output

| Field | Description |
|---|---|
| `status` | `success`, `no_match`, `not_found`, or `error` |
| `entries_count` | `0` or `1` (latest match only) |
| `entries[]` | Matched journal entry with `variables`, `parameters`, `template_id` |
| `error` / `message` | Present on failure or no match |

### Example

```json
{
  "case_number": "CS4539394M",
  "command": "WirelessSnmpDetails-AP",
  "use_servicenow": true
}
```

### REST equivalent

`POST /getJournalEntries` or `GET /getJournalEntries?case_number=...&command=...`

---

## 2. `mcp_ap_reachability`

Evaluates **AP Ethernet link status** from the latest `WirelessSnmpDetails-AP` journal entry.

Internally calls the same logic as `get_journal_entries`, then reads `ethernet_status`, `speed`, and `duplex` from `entries[0].variables`.

### Input

| Parameter | Required | Type | Description |
|---|---|---|---|
| `case_number` | Yes | string | Case number |
| `use_servicenow` | No | boolean | Default `true` |

### Evaluation matrix

| Ethernet status | Speed & duplex | Work note |
|---|---|---|
| Up | 100 Mbps full duplex | `Ethernet is up and optimal` |
| Up | Any other value | `Ethernet is up but not optimal (speed/duplex mismatch)` |
| Down | — | `Ethernet link is down` |
| Other | — | `AP ethernet degraded: status=<value> speed=<value> duplex=<value>` |

### Output

| Field | Description |
|---|---|
| `status` | `success`, `no_match`, `not_found`, or `error` |
| `ethernet_status`, `speed`, `duplex` | From journal variables |
| `evaluation` | `optimal`, `up_not_optimal`, `down`, or `degraded` |
| `work_note` | Recommended work note text |
| `entry` | Summary of matched journal entry |

### Example

```json
{
  "case_number": "CS4539394M"
}
```

---

## 3. `su_reachability`

Evaluates **SU reachability** from the latest `WirelessSnmpDetails-SU` journal entry and compares **SU uptime** against **current time minus `buffer_minutes`**.

Reads `ethernet_status`, `speed`, `duplex`, and `uptime` from entry variables.

**Comparison:** Reference window is `now - buffer_minutes` (default **15**). `uptime_less_than_case_age` is `true` when parsed uptime duration is less than the buffer, otherwise `false`. Comparison timestamps use **IST (Asia/Kolkata)**.

### Input

| Parameter | Required | Type | Description |
|---|---|---|---|
| `case_number` | Yes | string | Case number |
| `use_servicenow` | No | boolean | Default `true` |
| `buffer_minutes` | No | integer | Uptime comparison buffer in minutes; default `15` |

### Evaluation rules

| Condition | Work note |
|---|---|
| Ethernet **up** or **down** | `SU ethernet status <status> and <uptime>` |
| Ethernet **unknown** | `SU ethernet status unknown - proceeding with manual intervention` |
| Query fails / no entries | `AI agent has tried to run Guided-FLT but has faced interruption during the execution` |

### Output

| Field | Description |
|---|---|
| `status` | `success` or `unreachable` |
| `reachable` | `false` when journal lookup fails |
| `ethernet_status`, `speed`, `duplex`, `uptime` | From journal variables |
| `evaluation` | `up`, `down`, `unknown`, or `unreachable` |
| `work_note` | Recommended work note |
| `uptime_less_than_case_age` | `true` when uptime duration is less than `buffer_minutes`; `false` otherwise; `null` if comparison failed |
| `case_age_seconds` | Buffer window in seconds (`buffer_minutes * 60`); `null` if comparison failed |
| `comparison` | Uptime vs buffer details (includes `buffer_minutes`, `uptime_less_than_case_age`, `reference_point`) |
| `comparison_error` | Error message when comparison could not be completed |

### Example

```json
{
  "case_number": "CS5399570M",
  "buffer_minutes": 15
}
```

---

## 4. `mcp_update_case`

Adds a **customer-facing comment** to a ServiceNow case via the external **updateCase** integration API.

The `comments` parameter is an **FLT template name** (not free text). The server resolves it from `com/sify/templates/flt_template.json`.

### Available FLT templates

| Template name | Description |
|---|---|
| `Connectivity_Restored_Confirmation` | Customer notification that connectivity is restored |

### Input

| Parameter | Required | Type | Description |
|---|---|---|---|
| `case_number` | Yes | string | Case number |
| `comments` | Yes | string | FLT template name |
| `state` | No | string | Optional case state, e.g. `IN-PROGRESS` |

### Output

| Field | Description |
|---|---|
| `status` | ServiceNow integration status |
| `error` | `true` on failure |
| `correlationid`, `number`, `sys_id`, `message` | ServiceNow response fields |

### Example

```json
{
  "case_number": "CS5399570M",
  "comments": "Connectivity_Restored_Confirmation",
  "state": "IN-PROGRESS"
}
```

### REST equivalent

`POST /cases/update`

---

## 5. `update_case_flt_work_notes`

Renders the **FLT work-notes template** with a contact number and updates case **work notes** by `sys_id` (table API PUT).

Uses `SERVICENOW_URL` / `SERVICENOW_USERNAME` / `SERVICENOW_PASSWORD` (not updateCase credentials).

### Input

| Parameter | Required | Type | Description |
|---|---|---|---|
| `sysid` | Yes | string | ServiceNow case sys_id |
| `contact_number` | Yes | string | Injected into `{{contact number}}` placeholder |

### Output

| Field | Description |
|---|---|
| `result` | Raw ServiceNow table API response on success |
| `status`, `error` | Present on MCP tool exception |

### Example

```json
{
  "sysid": "39f038a4470447504bf2865b416d4304",
  "contact_number": "9876543210"
}
```

### REST equivalent

`PUT /cases/flt-work-notes`

---

## 6. `populate_and_update_ticket`

Populates a **work-note template** and **PATCH**es a ServiceNow **task** record with rendered `work_notes` and `state`.

Uses separate **work-note credentials** (`WORKNOTE_SERVICENOW_*`), not journal/case credentials.

### Available work-note templates

| Template name | File |
|---|---|
| `update_success_worknotes` | `com/sify/templates/worknote_templates.json` |

Template variables: `blocklist_group_name`, `no_of_indicators_received`, `skipped_ips`, `blocklist_action_result`, `state`.

### Input

| Parameter | Required | Type | Description |
|---|---|---|---|
| `ticket_sys_id` | Yes | string | Task sys_id |
| `template_name` | Yes | string | e.g. `update_success_worknotes` |
| `ticket_state` | Yes | string | ServiceNow task state |
| `blocklist_group_name` | Yes | string | Blocklist group name |
| `no_of_indicators_recieved` | Yes | string | Indicator count (note spelling: **recieved**) |
| `blocking_action_result` | Yes | string | Blocklist action result |
| `skipped_ips` | No | string | Skipped IPs; renders as `N/A` if empty |

### Output

| Field | Description |
|---|---|
| `success` | Whether the update succeeded |
| `message` | Human-readable result |
| `work_notes` | Rendered text sent to ServiceNow |
| `result` | Raw table API response |

### Example

```json
{
  "ticket_sys_id": "abc123def4567890",
  "template_name": "update_success_worknotes",
  "ticket_state": "3",
  "blocklist_group_name": "malicious-indicators",
  "no_of_indicators_recieved": "5",
  "skipped_ips": "10.0.0.1",
  "blocking_action_result": "3 indicators blocked"
}
```

### REST equivalents

- `GET /templates` — list work-note templates
- `POST /populate-and-update` — same logic as MCP tool

---

## Typical agent workflows

### Guided FLT — AP check

```
get_journal_entries (WirelessSnmpDetails-AP)
        or
mcp_ap_reachability
```

### Guided FLT — SU check

```
su_reachability
```

### Malicious indicator blocking

```
populate_and_update_ticket (update_success_worknotes)
```

### Customer connectivity restored notification

```
mcp_update_case (Connectivity_Restored_Confirmation)
```

---

## Exposing via ngrok (local dev)

The MCP server listens on port **8050** inside the container/pod. For local testing:

```bash
# If running locally on port 8050
ngrok http 8050
```

Use the ngrok HTTPS URL with the MCP path:

```
https://<ngrok-id>.ngrok-free.app/mcp
```

If behind `ROOT_PATH` (e.g. `/aizendev/sify-mcp-services`), include it in the client URL or configure ngrok to forward the full gateway path.

For Kubernetes, port-forward first:

```bash
kubectl port-forward -n aizendev svc/sify-mcp-services 8050:8050
ngrok http 8050
```

---

## Related files

| File | Purpose |
|---|---|
| [`mcp_manifest.latest.json`](mcp_manifest.latest.json) | Full input/output JSON schemas |
| [`com/sify/templates/flt_template.json`](com/sify/templates/flt_template.json) | FLT customer comment templates |
| [`com/sify/templates/worknote_templates.json`](com/sify/templates/worknote_templates.json) | Task work-note templates |
| [`SCHEMA_DOCUMENTATION.md`](SCHEMA_DOCUMENTATION.md) | Journal entry schema details |
| [`scripts/start_mcp_server.sh`](scripts/start_mcp_server.sh) | Server startup (port 8050) |

---

## Tool count verification

After deploy, confirm all tools are registered:

```bash
curl -s "http://<host>/<namespace>/sify-mcp-services/health" | jq '.tools // .'
```

Expected tools: **6** (`get_journal_entries`, `mcp_ap_reachability`, `su_reachability`, `mcp_update_case`, `update_case_flt_work_notes`, `populate_and_update_ticket`).
