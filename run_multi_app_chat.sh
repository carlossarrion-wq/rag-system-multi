#!/bin/bash

# Multi-App Chat Launcher Script
# Automatically detects Python 3 and launches the multi-app chat interface

# Get the directory where this script is located
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Define the Python script name and path
SCRIPT_NAME="multi_app_chat.py"
SCRIPT_PATH="$SCRIPT_DIR/scripts/$SCRIPT_NAME"

# Function to check if a command exists
command_exists() {
    command -v "$1" >/dev/null 2>&1
}

# Function to get Python 3 version
get_python3_version() {
    local python_cmd="$1"
    if command_exists "$python_cmd"; then
        local version=$($python_cmd --version 2>&1 | grep -oE '[0-9]+\.[0-9]+\.[0-9]+')
        local major=$(echo "$version" | cut -d. -f1)
        if [ "$major" = "3" ]; then
            echo "$version"
            return 0
        fi
    fi
    return 1
}

# Try to find Python 3
PYTHON_CMD=""
PYTHON_VERSION=""

# Check common Python 3 commands in order of preference
for cmd in python3 python3.11 python3.10 python3.9 python3.8 python; do
    if version=$(get_python3_version "$cmd"); then
        PYTHON_CMD="$cmd"
        PYTHON_VERSION="$version"
        break
    fi
done

# Check if we found a suitable Python 3
if [ -z "$PYTHON_CMD" ]; then
    echo "❌ Error: Python 3 not found!"
    echo "Please install Python 3.8 or higher."
    exit 1
fi

echo "🐍 Using Python: $PYTHON_CMD (version $PYTHON_VERSION)"
echo "📁 Script location: $SCRIPT_PATH"
echo "🚀 Launching Multi-App Chat Interface..."
echo "=" * 60

# Check if the script exists
if [ ! -f "$SCRIPT_PATH" ]; then
    echo "❌ Error: Script not found at $SCRIPT_PATH"
    exit 1
fi

# Execute the Python script with all passed arguments
exec "$PYTHON_CMD" "$SCRIPT_PATH" "$@"
