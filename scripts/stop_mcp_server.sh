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

# Find and kill the Sify MCP Services process
PIDS=$(pgrep -f "uvicorn.*com.sify.mcp_server:server_app" || true)

if [ -z "$PIDS" ]; then
    echo "Sify MCP Services is not running."
    exit 0
fi

echo "Stopping Sify MCP Services (PIDs: $PIDS)..."

# Send SIGTERM (graceful shutdown)
for PID in $PIDS; do
    if ps -p $PID > /dev/null; then
        echo "  Sending SIGTERM to process $PID..."
        kill -2 $PID 2>/dev/null || true
    fi
done

# Wait for processes to stop
sleep 2

# Check if any processes are still running
REMAINING=$(pgrep -f "uvicorn.*com.sify.mcp_server:server_app" || true)

if [ -n "$REMAINING" ]; then
    echo "  Some processes did not stop gracefully, forcing shutdown..."
    for PID in $REMAINING; do
        if ps -p $PID > /dev/null; then
            echo "  Sending SIGKILL to process $PID..."
            kill -9 $PID 2>/dev/null || true
        fi
    done
    sleep 1
fi

# Final check
FINAL_CHECK=$(pgrep -f "uvicorn.*com.sify.mcp_server:server_app" || true)

if [ -z "$FINAL_CHECK" ]; then
    echo "Sify MCP Services stopped successfully."
else
    echo "Warning: Some processes may still be running (PIDs: $FINAL_CHECK)"
    exit 1
fi
