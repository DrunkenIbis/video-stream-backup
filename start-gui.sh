#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
# Use distribution Tk/font rendering for the GUI; workers keep .venv.
gui_python="${DRTV_GUI_PYTHON:-/usr/bin/python3}"
if "$gui_python" -c 'import tkinter' >/dev/null 2>&1; then
    exec "$gui_python" drtv_gui.py "$@"
fi
exec .venv/bin/python drtv_gui.py "$@"
