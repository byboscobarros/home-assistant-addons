#!/opt/hermes/.venv/bin/python
"""Prepare the native Home Assistant plugin before a Hermes process starts."""
import fcntl
import json
import os
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv

DATA = Path("/opt/data")
HERMES = "/opt/hermes/.venv/bin/hermes"


def run_hermes(*args):
    return subprocess.run(
        [HERMES, *args], stdin=subprocess.DEVNULL, capture_output=True,
        text=True, check=True, timeout=90,
    )


def plugin_status():
    plugins = json.loads(run_hermes("plugins", "list", "--json").stdout)
    if not isinstance(plugins, list):
        raise ValueError("Hermes returned an invalid plugin list.")
    matches = [plugin for plugin in plugins
               if isinstance(plugin, dict) and plugin.get("name") == "homeassistant"]
    if len(matches) > 1:
        raise ValueError("Hermes returned multiple Home Assistant plugins.")
    return matches[0] if matches else None


def prepare_native_ha():
    load_dotenv(DATA / ".env", override=False)
    with (DATA / ".ha-hermes-plugin.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        plugin = plugin_status()
        if not os.environ.get("HASS_TOKEN"):
            if plugin and plugin.get("status") == "enabled":
                print("[ha-hermes] Disabling the native Home Assistant plugin.", flush=True)
                run_hermes("plugins", "disable", "homeassistant")
                plugin = plugin_status()
                if plugin and plugin.get("status") == "enabled":
                    raise ValueError("The Home Assistant plugin is still enabled after disabling it.")
            return
        if plugin is None:
            print("[ha-hermes] Installing the native Home Assistant plugin.", flush=True)
            run_hermes("plugins", "install", "homeassistant", "--enable", "--yes-deps")
        elif plugin.get("removed"):
            raise ValueError("The Home Assistant plugin was removed from the Hermes catalog.")
        elif plugin.get("status") != "enabled":
            print("[ha-hermes] Enabling the native Home Assistant plugin.", flush=True)
            run_hermes("plugins", "enable", "homeassistant")

        plugin = plugin_status()
        if not plugin or plugin.get("status") != "enabled" or plugin.get("removed"):
            raise ValueError("The Home Assistant plugin is not enabled after preparation.")


if __name__ == "__main__":
    try:
        prepare_native_ha()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"[ha-hermes] Native Home Assistant plugin preparation failed: {exc}", file=sys.stderr)
        sys.exit(1)
