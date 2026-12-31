#!/opt/hermes/.venv/bin/python
"""Load the add-on environment and launch Hermes' interactive TUI."""
import os
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv
from prepare_native_ha import prepare_native_ha

DATA = Path("/opt/data")
HERMES = "/opt/hermes/.venv/bin/hermes"

load_dotenv(DATA / ".env", override=False)
try:
    prepare_native_ha()
except (OSError, ValueError, subprocess.SubprocessError) as exc:
    print(f"[ha-hermes] Native Home Assistant plugin preparation failed: {exc}", file=sys.stderr, flush=True)
os.execv(HERMES, [HERMES, "--tui"])
