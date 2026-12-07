# Sify MCP Services Helm Chart

This Helm chart deploys Sify MCP Services to a Kubernetes cluster.

## Prerequisites

- Kubernetes cluster (1.19+)
- Helm 3.x
- Docker image for `sify-mcp-services` built and pushed to the registry

## Installation

### 1. Update values.yaml

Edit `values.yaml` to configure your deployment:

```yaml
enabled: true
name: sify-mcp-services
image: sify-mcp-services
image_tag: 1.0.0
image_registry: 172.16.26.41:5000

# ServiceNow Configuration
servicenow:
  url: "https://sifytesttemp3.service-now.com"
  username: "your-username"  # Or use secrets
  password: "your-password"   # Or use secrets

# Update Case API Configuration
update_case:
  username: "autotelcoagent"  # Or use secrets
  password: "P@ssw0rd@telco"  # Or use secrets
```

### 2. Using Secrets (Recommended)

For sensitive data, use the `secrets` section in `values.yaml`:

```yaml
secrets:
  SERVICENOW_USERNAME: "your-username"
  SERVICENOW_PASSWORD: "your-password"
  UPDATE_CASE_USERNAME: "autotelcoagent"
  UPDATE_CASE_PASSWORD: "P@ssw0rd@telco"
```

### 3. Install the Chart

```bash
helm install sify-mcp-services ./sify-mcp-services -n <namespace>
```

Or with a custom values file:

```bash
helm install sify-mcp-services ./sify-mcp-services -f my-values.yaml -n <namespace>
```

### 4. Upgrade the Chart

```bash
helm upgrade sify-mcp-services ./sify-mcp-services -n <namespace>
```

### 5. Uninstall the Chart

```bash
helm uninstall sify-mcp-services -n <namespace>
```

## Configuration

### Server Configuration

- `server.host`: Server host (default: "0.0.0.0")
- `server.port`: Server port (default: 8050)
- `server.base_url`: Base URL (auto-constructed if not provided)

### ServiceNow Configuration

- `servicenow.url`: ServiceNow instance URL
- `servicenow.username`: ServiceNow username (or use `secrets.SERVICENOW_USERNAME`)
- `servicenow.password`: ServiceNow password (or use `secrets.SERVICENOW_PASSWORD`)

### Update Case API Configuration

- `update_case.api_url`: Full API URL (optional, auto-constructed from `servicenow.url` if not set)
- `update_case.username`: Update case username (or use `secrets.UPDATE_CASE_USERNAME`)
- `update_case.password`: Update case password (or use `secrets.UPDATE_CASE_PASSWORD`)

### Templates Configuration

- `templates.file_path`: Path to templates file inside container (default: "/app/templates/optimized_templates.json")
- `templates.configmap_enabled`: Enable ConfigMap for templates (default: false)

### Resource Limits

- `resources.requests.cpu`: CPU request (default: "1")
- `resources.requests.memory`: Memory request (default: "1Gi")
- `resources.limits.cpu`: CPU limit (default: "2")
- `resources.limits.memory`: Memory limit (default: "2Gi")

## Environment Variables

The following environment variables are set in the deployment:

- `SERVICENOW_URL`: ServiceNow instance URL
- `SERVICENOW_USERNAME`: ServiceNow username
- `SERVICENOW_PASSWORD`: ServiceNow password
- `UPDATE_CASE_API_URL`: Update case API URL (optional)
- `UPDATE_CASE_USERNAME`: Update case username
- `UPDATE_CASE_PASSWORD`: Update case password
- `TEMPLATES_FILE`: Path to templates file
- `PYTHONUNBUFFERED`: Set to "1"
- `PYTHONDONTWRITEBYTECODE`: Set to "1"
- `PYTHONPATH`: Set to "/app"

## Health Checks

The deployment includes:

- **Readiness Probe**: HTTP GET `/health` (initial delay: 10s, period: 10s)
- **Liveness Probe**: HTTP GET `/health` (initial delay: 30s, period: 20s)

## Volumes

- `logs`: EmptyDir volume mounted at `/app/logs` for application logs
- `templates`: ConfigMap volume (optional) mounted at `/app/com/sify/templates` for templates file

## Service

The chart creates a ClusterIP service exposing the server on port 8050 (configurable).

## Ingress

The chart includes an optional Ingress resource with path `/sify-mcp-services` (configurable).

## Notes

- The chart is disabled by default (`enabled: false`). Set `enabled: true` to deploy.
- Templates file should be included in the Docker image at the specified path, or use ConfigMap if `templates.configmap_enabled: true`.
- All sensitive credentials should be managed via Kubernetes Secrets (using the `secrets` section in values.yaml).
