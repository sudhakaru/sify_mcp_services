# Sify MCP Services Helm Chart Installation Guide

This guide explains how to install Sify MCP Services using the Helm chart.

## Prerequisites

- Kubernetes cluster access
- Helm 3.x installed
- kubectl configured to access your cluster
- Docker image built and pushed to the registry

## Quick Start

### 1. Set Required Environment Variables

```bash
# Required: ServiceNow Configuration
export SERVICENOW_URL="https://sifytesttemp3.service-now.com"
export SERVICENOW_USERNAME="your_username@sifycorp.com"
export SERVICENOW_PASSWORD="your_password"

# Required: Update Case API Configuration
export UPDATE_CASE_USERNAME="autotelcoagent"
export UPDATE_CASE_PASSWORD="your_password"

# Optional: Override default values
export NAMESPACE="default"                    # Kubernetes namespace (default: default)
export RELEASE_NAME="sify-mcp-services"     # Helm release name (default: sify-mcp-services)
export IMAGE_REGISTRY="172.16.26.41:5000"    # Docker registry (default: 172.16.26.41:5000)
export IMAGE_NAME="sify-mcp-services"       # Image name (default: sify-mcp-services)
export IMAGE_TAG="1.0.0"                      # Image tag (default: 1.0.0)
export MCP_SERVER_PORT="8050"                 # Server port (default: 8050)
```

### 2. Run Installation Script

```bash
cd helmcharts/sify-mcp-services-helmcharts-1.0.0/sify-mcp-services
./install.sh
```

### 3. Upgrade Existing Installation

```bash
helm upgrade sify-mcp-services . -n <namespace>
```

## Environment Variables Reference

### Required Variables

| Variable | Description | Example |
|----------|-------------|---------|
| `SERVICENOW_URL` | ServiceNow instance URL | `https://sifytesttemp3.service-now.com` |
| `SERVICENOW_USERNAME` | ServiceNow username | `your_username@sifycorp.com` |
| `SERVICENOW_PASSWORD` | ServiceNow password | `your_password` |
| `UPDATE_CASE_USERNAME` | Update Case API username | `autotelcoagent` |
| `UPDATE_CASE_PASSWORD` | Update Case API password | `your_password` |

### Optional Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `NAMESPACE` | Kubernetes namespace | `default` |
| `RELEASE_NAME` | Helm release name | `sify-mcp-services` |
| `IMAGE_REGISTRY` | Docker registry URL | `172.16.26.41:5000` |
| `IMAGE_NAME` | Docker image name | `sify-mcp-services` |
| `IMAGE_TAG` | Docker image tag | `1.0.0` |
| `IMAGE_PULL_POLICY` | Image pull policy | `Always` |
| `IMAGE_SECRET` | Image pull secret name | (empty) |
| `MCP_SERVER_HOST` | Server host | `0.0.0.0` |
| `MCP_SERVER_PORT` | Server port | `8050` |
| `MCP_SERVER_URL` | Server base URL | (auto-constructed) |
| `UPDATE_CASE_API_URL` | Full Update Case API URL | (auto-constructed from SERVICENOW_URL) |
| `INGRESS_CLASSNAME` | Ingress class name | `nginx` |
| `TEMPLATES_FILE` | Templates file path in container | `/app/templates/optimized_templates.json` |
| `TEMPLATES_CONFIGMAP_ENABLED` | Enable ConfigMap for templates | `false` |
| `RESOURCE_CPU_REQUEST` | CPU request | `1` |
| `RESOURCE_MEMORY_REQUEST` | Memory request | `1Gi` |
| `RESOURCE_CPU_LIMIT` | CPU limit | `2` |
| `RESOURCE_MEMORY_LIMIT` | Memory limit | `2Gi` |

## Installation Examples

### Example 1: Basic Installation

```bash
export SERVICENOW_URL="https://sifytesttemp3.service-now.com"
export SERVICENOW_USERNAME="user@sifycorp.com"
export SERVICENOW_PASSWORD="password123"
export UPDATE_CASE_USERNAME="autotelcoagent"
export UPDATE_CASE_PASSWORD="P@ssw0rd@telco"

./install.sh
```

### Example 2: Custom Namespace and Image

```bash
export NAMESPACE="sify-services"
export RELEASE_NAME="sify-mcp-services-prod"
export IMAGE_TAG="1.0.1"
export SERVICENOW_URL="https://sifytesttemp3.service-now.com"
export SERVICENOW_USERNAME="user@sifycorp.com"
export SERVICENOW_PASSWORD="password123"
export UPDATE_CASE_USERNAME="autotelcoagent"
export UPDATE_CASE_PASSWORD="P@ssw0rd@telco"

./install.sh
```

### Example 3: Using .env File

Create a `.env` file:

```bash
# .env
export SERVICENOW_URL="https://sifytesttemp3.service-now.com"
export SERVICENOW_USERNAME="user@sifycorp.com"
export SERVICENOW_PASSWORD="password123"
export UPDATE_CASE_USERNAME="autotelcoagent"
export UPDATE_CASE_PASSWORD="P@ssw0rd@telco"
export NAMESPACE="sify-services"
export IMAGE_TAG="1.0.1"
```

Then source and install:

```bash
source .env
./install.sh
```

## Verification

After installation, verify the deployment:

```bash
# Check pods
kubectl get pods -n $NAMESPACE -l app=$RELEASE_NAME

# Check service
kubectl get svc -n $NAMESPACE -l app.kubernetes.io/name=$RELEASE_NAME

# Check logs
kubectl logs -n $NAMESPACE -l app=$RELEASE_NAME -f

# Check Helm release status
helm status $RELEASE_NAME -n $NAMESPACE
```

## Troubleshooting

### Pod Not Starting

```bash
# Check pod events
kubectl describe pod -n $NAMESPACE -l app=$RELEASE_NAME

# Check logs
kubectl logs -n $NAMESPACE -l app=$RELEASE_NAME
```

### Configuration Issues

```bash
# View current Helm values
helm get values $RELEASE_NAME -n $NAMESPACE

# View all values (including defaults)
helm get values $RELEASE_NAME -n $NAMESPACE --all
```

### Uninstall

```bash
helm uninstall $RELEASE_NAME -n $NAMESPACE
```

## Security Notes

⚠️ **Important:** 
- Never commit `.env` files or hardcode credentials
- Use Kubernetes Secrets for sensitive data in production
- The install script uses environment variables which are passed to Helm as values
- Secrets are stored in Kubernetes Secrets created by the Helm chart

## Support

For issues or questions, contact the development team.
