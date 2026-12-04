#!/bin/bash
# Author: Jacob Wills-Brennan
# Double-click to set up and start Timberwick Support at http://localhost:8000 (macOS).
# Also works on Linux: bash easystart.command
# The work is done by scripts/easystart.py; this file only finds Python 3.12 or newer.

cd "$(dirname "$0")" || exit 1

PY=""
for candidate in python3.13 python3.12 python3 python; do
    if command -v "$candidate" >/dev/null 2>&1 &&
        "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
        PY="$candidate"
        break
    fi
done

if [ -z "$PY" ]; then
    echo
    echo "Python 3.12 or newer was not found."
    echo
    echo "1. Download Python from https://www.python.org/downloads/"
    echo "2. Double-click easystart.command again."
    echo
    read -r -p "Press Enter to close this window."
    exit 1
fi

"$PY" scripts/easystart.py "$@"
status=$?
if [ "$status" -ne 0 ] && [ "$status" -ne 130 ]; then
    echo
    echo "Timberwick Support stopped with an error. See the messages above."
    read -r -p "Press Enter to close this window."
fi
exit "$status"
