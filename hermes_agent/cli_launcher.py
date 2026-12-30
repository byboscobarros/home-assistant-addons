#!/opt/hermes/.venv/bin/python
"""Load the add-on environment and launch Hermes' interactive TUI."""
import json
import os
import time
from pathlib import Path

from configure import UI_SETTINGS_FILE
from dotenv import load_dotenv

DATA = Path("/opt/data")
HERMES = "/opt/hermes/.venv/bin/hermes"

while True:
    settings = json.loads((DATA / UI_SETTINGS_FILE).read_text(encoding="utf-8"))
    if isinstance(settings, dict) and settings.get("cli_enabled") is True:
        break
    time.sleep(1)

load_dotenv(DATA / ".env", override=False)
os.execv(HERMES, [HERMES, "--tui"])
