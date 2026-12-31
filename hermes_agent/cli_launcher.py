#!/opt/hermes/.venv/bin/python
"""Load the add-on environment and launch Hermes' interactive TUI."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from configure import UI_SETTINGS_FILE
from dotenv import load_dotenv
from prepare_native_ha import prepare_native_ha

DATA = Path("/opt/data")
HERMES = "/opt/hermes/.venv/bin/hermes"

while True:
    settings = json.loads((DATA / UI_SETTINGS_FILE).read_text(encoding="utf-8"))
    if isinstance(settings, dict) and settings.get("cli_enabled") is True:
        break
    time.sleep(1)

load_dotenv(DATA / ".env", override=False)
try:
    prepare_native_ha()
except (OSError, ValueError, subprocess.SubprocessError) as exc:
    print(f"[ha-hermes] Native Home Assistant plugin preparation failed: {exc}", file=sys.stderr, flush=True)
os.execv(HERMES, [HERMES, "--tui"])
