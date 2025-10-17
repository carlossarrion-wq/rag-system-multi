#!/bin/bash
# Wrapper script to ensure Python 3 is used for the Multi-App AWS Ingestion Manager
# This script automatically detects and uses Python 3 even if 'python' points to Python 2.x

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_NAME="multi_app_aws_ingestion_manager.py"
SCRIPT_PATH="$SCRIPT_DIR/scripts/$SCRIPT_NAME"

# Check if the script exists
if [ ! -f "$SCRIPT_PATH" ]; then
    echo "Error: $SCRIPT_NAME not found in $SCRIPT_DIR"
    exit 1
fi

# Try to find Python 3
if command -v python3 >/dev/null 2>&1; then
    PYTHON_CMD="python3"
elif command -v python >/dev/null 2>&1; then
    # Check if python is actually Python 3
    PYTHON_VERSION=$(python -c "import sys; print(sys.version_info.major)" 2>/dev/null)
    if [ "$PYTHON_VERSION" = "3" ]; then
        PYTHON_CMD="python"
    else
        echo "Error: Python 3 is required but not found. Please install Python 3 or ensure 'python3' command is available."
        exit 1
    fi
else
    echo "Error: No Python interpreter found. Please install Python 3."
    exit 1
fi

# Execute the script with Python 3
exec "$PYTHON_CMD" "$SCRIPT_PATH" "$@"
