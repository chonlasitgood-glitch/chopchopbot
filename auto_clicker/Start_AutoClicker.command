#!/bin/bash
set -e
cd "$(dirname "$0")"

if [ -x "../.venv/bin/python" ]; then
    PY="../.venv/bin/python"
elif [ -x ".venv/bin/python" ]; then
    PY=".venv/bin/python"
else
    echo "Creating virtual environment for Auto-Clicker..."
    python3 -m venv .venv
    .venv/bin/pip install --upgrade pip
    .venv/bin/pip install pynput pyobjc-framework-Quartz pyobjc-framework-Cocoa
    PY=".venv/bin/python"
fi

echo "========================================="
echo "  Auto-Clicker (macOS Native Overlay)"
echo "  F6 = Start/Toggle | F7 = Stop | F8 = Quit"
echo "========================================="
exec "$PY" auto_clicker.py
