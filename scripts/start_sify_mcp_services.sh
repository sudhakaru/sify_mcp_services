#!/bin/bash
# Script to start Sify MCP Services as a background process

# Get the directory where this script is located
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

# Change to project root
cd "$PROJECT_ROOT" || exit 1

# Create logs directory if it doesn't exist
LOG_DIR="$PROJECT_ROOT/logs"
mkdir -p "$LOG_DIR"

# PID file location
PID_FILE="$PROJECT_ROOT/sify_mcp_services.pid"
LOG_FILE="$LOG_DIR/sify_mcp_services.log"

# Check if server is already running
if [ -f "$PID_FILE" ]; then
    PID=$(cat "$PID_FILE")
    if ps -p "$PID" > /dev/null 2>&1; then
        echo "Sify MCP Services is already running (PID: $PID)"
        echo "Use stop_sify_mcp_services.sh to stop it first"
        exit 1
    else
        # Remove stale PID file
        rm -f "$PID_FILE"
    fi
fi

# Activate virtual environment
if [ -f "venv/bin/activate" ]; then
    source venv/bin/activate
else
    echo "Error: Virtual environment not found at venv/bin/activate"
    exit 1
fi

# Check required environment variables
if [ -z "$SERVICENOW_URL" ] || [ -z "$SERVICENOW_USERNAME" ] || [ -z "$SERVICENOW_PASSWORD" ]; then
    echo "Warning: ServiceNow credentials not set. Set SERVICENOW_URL, SERVICENOW_USERNAME, SERVICENOW_PASSWORD"
fi

# Check Update Case API environment variables (optional, only needed if using /cases/update endpoint)
if [ -z "$UPDATE_CASE_USERNAME" ] || [ -z "$UPDATE_CASE_PASSWORD" ]; then
    echo "Warning: Update Case API credentials not set. Set UPDATE_CASE_USERNAME and UPDATE_CASE_PASSWORD to use /cases/update endpoint"
    echo "  Note: API URL will be constructed from SERVICENOW_URL if UPDATE_CASE_API_URL is not set"
fi

if [ -z "$WORKNOTE_SERVICENOW_URL" ] || [ -z "$WORKNOTE_SERVICENOW_USERNAME" ] || [ -z "$WORKNOTE_SERVICENOW_PASSWORD" ]; then
    echo "Warning: Work-note ServiceNow credentials not set. Set WORKNOTE_SERVICENOW_URL, WORKNOTE_SERVICENOW_USERNAME, WORKNOTE_SERVICENOW_PASSWORD to use /populate-and-update"
fi

# Always use default templates file (ignore any existing TEMPLATES_FILE)
DEFAULT_TEMPLATES="com/sify/templates/optimized_templates.json"
if [ -f "$DEFAULT_TEMPLATES" ]; then
    export TEMPLATES_FILE="$DEFAULT_TEMPLATES"
    echo "Using default templates file: $DEFAULT_TEMPLATES"
else
    echo "Error: Default templates file not found: $DEFAULT_TEMPLATES"
    echo "Please ensure the default templates file exists"
    exit 1
fi

if [ -n "$TEMPLATES_FILE" ] && [ ! -f "$TEMPLATES_FILE" ]; then
    echo "Error: Templates file not found: $TEMPLATES_FILE"
    echo "Please check the TEMPLATES_FILE path and ensure the file exists"
    exit 1
fi

# Set defaults if not set
export MCP_SERVER_HOST=${MCP_SERVER_HOST:-0.0.0.0}
export MCP_SERVER_PORT=${MCP_SERVER_PORT:-8050}

echo "Starting Sify MCP Services..."
echo "  Host: $MCP_SERVER_HOST"
echo "  Port: $MCP_SERVER_PORT"
echo "  Templates: $TEMPLATES_FILE"
echo ""

# Run the server in background
echo "Starting server in background..."
nohup python -m com.sify.mcp_server > "$LOG_FILE" 2>&1 &
SERVER_PID=$!

# Save PID
echo "$SERVER_PID" > "$PID_FILE"

# Wait a moment to check if server started successfully
sleep 2

if ps -p "$SERVER_PID" > /dev/null 2>&1; then
    echo "✓ Sify MCP Services started successfully (PID: $SERVER_PID)"
    echo "  Log file: $LOG_FILE"
    echo "  Log directory: $LOG_DIR"
    echo "  PID file: $PID_FILE"
    echo ""
    echo "To stop the server, run:"
    echo "  ./scripts/stop_sify_mcp_services.sh"
    echo ""
    echo "To view logs:"
    echo "  tail -f $LOG_FILE"
else
    echo "✗ Failed to start Sify MCP Services"
    echo "Check the log file for details: $LOG_FILE"
    rm -f "$PID_FILE"
    exit 1
fi
