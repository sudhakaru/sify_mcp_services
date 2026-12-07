#!/bin/bash
#********************************************************************************************
# This program is an unpublished work fully protected by the United States
# copyright laws and is considered a trade secret belonging to Sify Corp.
# To the extent that this work may be considered "published", the following notice applies
# "(C) 2026, Sify Corp."
#
# Any unauthorized use, reproduction, distribution, display, modification,
# or disclosure of this program is strictly prohibited.
#
#********************************************************************************************

set -e

HOST="${MCP_SERVER_HOST:-0.0.0.0}"
PORT="${MCP_SERVER_PORT:-8050}"
ROOT_PATH="${ROOT_PATH:-}"
FORWARDED_ALLOW_IPS="${FORWARDED_ALLOW_IPS:-*}"

UVICORN_ARGS=(
  com.sify.mcp_server:server_app
  --host "${HOST}"
  --port "${PORT}"
  --proxy-headers
)

if [ -n "${ROOT_PATH}" ]; then
  UVICORN_ARGS+=(--root-path "${ROOT_PATH}")
fi

if [ -n "${FORWARDED_ALLOW_IPS}" ]; then
  UVICORN_ARGS+=(--forwarded-allow-ips "${FORWARDED_ALLOW_IPS}")
fi

# Foreground + stdout so kubectl logs / Docker logs show startup failures.
# tini (ENTRYPOINT) forwards SIGTERM to this process via exec.
exec uvicorn "${UVICORN_ARGS[@]}"
