# Helm Chart Updates - MCP 421 Fix

## Changes Made

Added environment variables to fix the **421 Misdirected Request** error when accessing the MCP endpoint through Kubernetes ingress.

## Updated Files

### 1. `templates/deployment.yaml`

Added two new environment variables in the deployment:

```yaml
# Proxy/Ingress Configuration (for MCP 421 fix)
{{- if .Values.server.forwarded_allow_ips }}
- name: FORWARDED_ALLOW_IPS
  value: "{{ .Values.server.forwarded_allow_ips }}"
{{- end }}
{{- if .Values.server.root_path }}
- name: ROOT_PATH
  value: "{{ .Values.server.root_path }}"
{{- end }}
```

### 2. `values.yaml`

Added configuration values:

```yaml
server:
  # ... existing config ...
  # Proxy/Ingress Configuration (for MCP 421 Misdirected Request fix)
  forwarded_allow_ips: "*"  # Allow forwarded headers from any IP
  root_path: "/sify-mcp-services"  # Ingress path prefix (must match ingress path)
```

## Configuration Options

### `forwarded_allow_ips`

Controls which IPs can send forwarded headers. Options:

- `"*"` - Allow from any IP (default, suitable for internal clusters)
- `"10.233.0.0/16,172.16.0.0/16"` - Specific CIDR ranges (more secure)
- `""` or omit - Use uvicorn default (may cause 421 errors)

**Recommendation**: Use `"*"` for internal clusters, or specify your pod network CIDR ranges.

### `root_path`

The ingress path prefix. Must match the ingress configuration:

- Current ingress path: `/sify-mcp-services(/|$)(.*)`
- Set `root_path: "/sify-mcp-services"` to match

If you change the ingress path, update this value accordingly.

## Usage

### Default Configuration (Recommended)

The default values work for most deployments:

```yaml
server:
  forwarded_allow_ips: "*"
  root_path: "/sify-mcp-services"
```

### Custom Configuration

For more secure setups, specify CIDR ranges:

```yaml
server:
  forwarded_allow_ips: "10.233.0.0/16,172.16.0.0/16"
  root_path: "/sify-mcp-services"
```

### Disable (Not Recommended)

To disable these settings, set to empty or omit:

```yaml
server:
  forwarded_allow_ips: ""  # Will not set env var
  root_path: ""  # Will not set env var
```

**Warning**: Disabling may cause 421 errors when accessing through ingress.

## Verification

After deploying, check the pod environment variables:

```bash
kubectl exec <pod-name> -- env | grep -E "FORWARDED_ALLOW_IPS|ROOT_PATH"
```

Should show:
```
FORWARDED_ALLOW_IPS=*
ROOT_PATH=/sify-mcp-services
```

## Testing

Test the MCP endpoint:

```bash
curl -X POST "http://172.16.26.125/sify-mcp-services/mcp" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"test","version":"1.0"}}}' \
  -i | grep -E "HTTP|mcp-session-id"
```

Should return:
```
HTTP/1.1 200 OK
mcp-session-id: <session-id>
```

Not:
```
HTTP/1.1 421 Misdirected Request
```

## Related Files

- `com/sify/mcp_server.py` - Server code that uses these env vars
- `MCP_421_FIX.md` - Detailed explanation of the fix
