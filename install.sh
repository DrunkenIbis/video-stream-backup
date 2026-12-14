#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
# Do not remove browser builds used by other local projects.
PLAYWRIGHT_SKIP_BROWSER_GC=1 .venv/bin/python -m playwright install chromium
printf '\nInstalleret. Kontrollér at ffmpeg/ffprobe kan dekode H.264 og AAC.\n'
printf 'Start: .venv/bin/python drtv_backup.py login\n'
