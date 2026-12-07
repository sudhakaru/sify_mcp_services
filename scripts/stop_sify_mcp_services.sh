#!/bin/bash
# Script to stop Sify MCP Services

# Get the directory where this script is located
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

# PID file location
PID_FILE="$PROJECT_ROOT/sify_mcp_services.pid"

# Check if PID file exists
if [ ! -f "$PID_FILE" ]; then
    echo "Sify MCP Services is not running (PID file not found)"
    exit 0
fi

# Read PID
PID=$(cat "$PID_FILE")

# Check if process is still running
if ! ps -p "$PID" > /dev/null 2>&1; then
    echo "Sify MCP Services is not running (process not found)"
    rm -f "$PID_FILE"
    exit 0
fi

# Stop the server
echo "Stopping Sify MCP Services (PID: $PID)..."
kill "$PID"

# Wait for process to stop
for i in {1..10}; do
    if ! ps -p "$PID" > /dev/null 2>&1; then
        echo "✓ Sify MCP Services stopped successfully"
        rm -f "$PID_FILE"
        exit 0
    fi
    sleep 1
done

# If still running, force kill
if ps -p "$PID" > /dev/null 2>&1; then
    echo "Force killing Sify MCP Services..."
    kill -9 "$PID"
    sleep 1
    if ! ps -p "$PID" > /dev/null 2>&1; then
        echo "✓ Sify MCP Services force stopped"
        rm -f "$PID_FILE"
        exit 0
    else
        echo "✗ Failed to stop Sify MCP Services"
        exit 1
    fi
fi
