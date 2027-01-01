#!/opt/hermes/.venv/bin/python
"""Serve add-on settings behind the ingress-only reverse proxy."""
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from urllib.parse import urlsplit

from configure import (
    ConfigurationError,
    RESTART_PENDING_FILE,
    load_ui_settings,
    normalize_ui_settings,
    save_ui_settings,
    supervisor_options,
)

DATA = Path("/opt/data")
HTML = Path(__file__).with_name("config_ui.html")
TERMINAL_HTML = Path(__file__).with_name("terminal.html")
REVERSE_PROXY_IP = "127.0.0.1"
PORT = 8098
SUPERVISOR_STATES_URL = "http://supervisor/core/api/states"
SUPERVISOR_RESTART_URL = "http://supervisor/addons/self/restart"


def gateway_ready():
    from gateway.control_socket import identify_gateway
    gateway = identify_gateway(DATA, timeout=1)
    return gateway is not None and gateway.get("state") == "ready"


def restart_addon(server):
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        error = "Supervisor token is unavailable."
    else:
        request = Request(SUPERVISOR_RESTART_URL, data=b"{}", method="POST", headers={
            "Authorization": f"Bearer {token}", "Content-Type": "application/json",
        })
        try:
            with urlopen(request, timeout=30):
                return
        except HTTPError as exc:
            error = f"Supervisor rejected the restart (HTTP {exc.code})."
        except (URLError, TimeoutError, OSError):
            error = "Could not request an add-on restart from the Supervisor."
    with server.settings_lock:
        server.restart_error = error
        server.restarting = False


def homeassistant_domains():
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        raise ConfigurationError("Supervisor token is unavailable.")
    request = Request(SUPERVISOR_STATES_URL, headers={"Authorization": f"Bearer {token}"})
    try:
        with urlopen(request, timeout=10) as response:
            states = json.load(response)
    except HTTPError as exc:
        raise ConfigurationError(f"Home Assistant returned HTTP {exc.code} while loading domains.") from exc
    except (URLError, TimeoutError, OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ConfigurationError("Could not load domains from Home Assistant.") from exc
    if not isinstance(states, list):
        raise ConfigurationError("Home Assistant returned an invalid state list.")
    domains = set()
    for state in states:
        if not isinstance(state, dict) or not isinstance(state.get("entity_id"), str):
            raise ConfigurationError("Home Assistant returned an invalid entity.")
        domain, separator, entity = state["entity_id"].partition(".")
        if not separator or not re.fullmatch(r"[a-z0-9_]+", domain) or not entity:
            raise ConfigurationError("Home Assistant returned an invalid entity ID.")
        domains.add(domain)
    return sorted(domains)


def reconfigure_switch():
    switch = supervisor_options().get("reconfigure", False)
    if not isinstance(switch, bool):
        raise ConfigurationError("Invalid reconfigure switch from the Supervisor.")
    return switch


class ConfigHandler(BaseHTTPRequestHandler):
    server_version = "HermesConfig/1.0"

    def _send(self, status, content_type, body):
        body = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _allowed(self):
        return self.client_address[0] == REVERSE_PROXY_IP

    def _json(self, status, payload):
        self._send(status, "application/json; charset=utf-8",
                   json.dumps(payload, separators=(",", ":")))

    def _redirect(self, location):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _needs_setup(self):
        with self.server.settings_lock:
            switch = reconfigure_switch()
            settings = load_ui_settings(DATA, {})
            if switch != settings["reconfigure_seen"]:
                settings["reconfigure_seen"] = switch
                settings["setup_complete"] = False
                save_ui_settings(DATA, settings)
            return not settings["setup_complete"] or (DATA / RESTART_PENDING_FILE).exists()

    def do_GET(self):
        if not self._allowed():
            self._send(403, "text/plain; charset=utf-8", "Forbidden")
            return
        path = urlsplit(self.path).path
        if path in ("/", "", "/terminal"):
            try:
                needs_setup = self._needs_setup()
                if path == "/terminal" and needs_setup:
                    self._redirect("./")
                    return
                if path != "/terminal" and not needs_setup:
                    self._redirect("terminal")
                    return
            except (ConfigurationError, OSError, json.JSONDecodeError) as exc:
                self._send(502, "text/plain; charset=utf-8", str(exc))
                return
            page = TERMINAL_HTML if path == "/terminal" else HTML
            self._send(200, "text/html; charset=utf-8", page.read_text(encoding="utf-8"))
        elif path == "/api/settings":
            settings = load_ui_settings(DATA, {})
            secrets = ("desktop_password", "desktop_session_token", "mcp_token", "api_key", "model_api_key")
            public = {key: value for key, value in settings.items()
                      if key not in secrets}
            for key in secrets:
                public[f"has_{key}"] = bool(settings.get(key))
            self._json(200, public)
        elif path == "/api/cli-enabled":
            settings = load_ui_settings(DATA, {})
            if settings["setup_complete"] and not (DATA / RESTART_PENDING_FILE).exists():
                self._send(204, "text/plain; charset=utf-8", b"")
            else:
                self._send(403, "text/plain; charset=utf-8", "CLI access is disabled.")
        elif path == "/api/domains":
            try:
                self._json(200, {"domains": homeassistant_domains()})
            except ConfigurationError as exc:
                self._json(502, {"error": str(exc)})
        elif path == "/api/status":
            with self.server.settings_lock:
                self.server.restart_in_progress()
                error = self.server.restart_error
            self._json(200, {
                "boot_id": self.server.boot_id,
                "gateway_ready": gateway_ready(),
                "restart_error": error,
            })
        else:
            self._send(404, "text/plain; charset=utf-8", "Not found")

    def do_POST(self):
        if not self._allowed():
            self._send(403, "text/plain; charset=utf-8", "Forbidden")
            return
        path = urlsplit(self.path).path
        if path == "/api/reconfigure":
            try:
                with self.server.settings_lock:
                    if self.server.restart_in_progress():
                        raise ConfigurationError("The add-on is restarting.")
                    settings = load_ui_settings(DATA, {})
                    settings["setup_complete"] = False
                    save_ui_settings(DATA, settings)
            except (ConfigurationError, OSError, json.JSONDecodeError) as exc:
                self._json(400, {"error": str(exc)})
                return
            self._json(200, {"ok": True})
            return
        if path == "/api/restart":
            with self.server.settings_lock:
                if not (DATA / RESTART_PENDING_FILE).exists() or self.server.restart_in_progress():
                    self._json(409, {"error": "No restart is pending or a restart is already in progress."})
                    return
                self.server.restarting = True
                self.server.restart_started = time.monotonic()
                self.server.restart_error = None
            try:
                self._json(202, {"boot_id": self.server.boot_id})
                self.wfile.flush()
            finally:
                threading.Thread(target=restart_addon, args=(self.server,), daemon=True).start()
            return
        if path != "/api/settings":
            self._send(404, "text/plain; charset=utf-8", "Not found")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 32768:
                raise ConfigurationError("Invalid request size.")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ConfigurationError("Settings must be a JSON object.")
            with self.server.settings_lock:
                if self.server.restart_in_progress():
                    raise ConfigurationError("The add-on is restarting.")
                current = load_ui_settings(DATA, {})
                settings = normalize_ui_settings(payload, current)
                settings["reconfigure_seen"] = reconfigure_switch()
                pending = DATA / RESTART_PENDING_FILE
                if any(settings[key] != current[key] for key in settings
                       if key not in ("setup_complete", "reconfigure_seen", "legacy_cleanup_pending")):
                    pending.touch(mode=0o600, exist_ok=True)
                settings["setup_complete"] = True
                save_ui_settings(DATA, settings)
                restart_required = pending.exists()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError, OSError) as exc:
            self._json(400, {"error": str(exc)})
            return
        self._json(200, {"ok": True, "restart_required": restart_required})

    def log_message(self, _format, *_args):
        return


class ConfigServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # PID 1 survives UI service restarts but changes when the container restarts.
        self.boot_id = Path("/proc/1/stat").read_text().rsplit(")", 1)[1].split()[19]
        self.settings_lock = threading.Lock()
        self.restarting = False
        self.restart_started = 0
        self.restart_error = None

    def restart_in_progress(self):
        if self.restarting and time.monotonic() - self.restart_started >= 120:
            self.restarting = False
            self.restart_error = "The Supervisor did not restart the add-on. Save again to retry."
        return self.restarting


if __name__ == "__main__":
    os.umask(0o077)
    ConfigServer(("127.0.0.1", PORT), ConfigHandler).serve_forever()
