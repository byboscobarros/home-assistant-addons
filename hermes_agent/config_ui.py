#!/opt/hermes/.venv/bin/python
"""Serve add-on settings behind the ingress-only reverse proxy."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from configure import (
    ConfigurationError,
    load_ui_settings,
    normalize_ui_settings,
    save_ui_settings,
)

DATA = Path("/opt/data")
HTML = Path(__file__).with_name("config_ui.html")
REVERSE_PROXY_IP = "127.0.0.1"
PORT = 8098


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

    def do_GET(self):
        if not self._allowed():
            self._send(403, "text/plain; charset=utf-8", "Forbidden")
            return
        path = urlsplit(self.path).path
        if path in ("/", ""):
            self._send(200, "text/html; charset=utf-8",
                       HTML.read_text(encoding="utf-8"))
        elif path == "/api/settings":
            settings = load_ui_settings(DATA, {})
            public = {key: value for key, value in settings.items()
                      if key not in ("desktop_password", "desktop_session_token")}
            public["has_desktop_password"] = bool(settings.get("desktop_password"))
            public["has_desktop_session_token"] = bool(settings.get("desktop_session_token"))
            self._json(200, public)
        elif path == "/api/cli-enabled":
            settings = load_ui_settings(DATA, {})
            if settings.get("cli_enabled") is True:
                self._send(204, "text/plain; charset=utf-8", b"")
            else:
                self._send(403, "text/plain; charset=utf-8", "CLI access is disabled.")
        else:
            self._send(404, "text/plain; charset=utf-8", "Not found")

    def do_POST(self):
        if not self._allowed():
            self._send(403, "text/plain; charset=utf-8", "Forbidden")
            return
        if urlsplit(self.path).path != "/api/settings":
            self._send(404, "text/plain; charset=utf-8", "Not found")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 32768:
                raise ConfigurationError("Invalid request size.")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ConfigurationError("Settings must be a JSON object.")
            current = load_ui_settings(DATA, {})
            settings = normalize_ui_settings(payload, current)
            save_ui_settings(DATA, settings)
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError, OSError) as exc:
            self._json(400, {"error": str(exc)})
            return
        self._json(200, {"ok": True, "restart_required": True})

    def log_message(self, _format, *_args):
        return


class ConfigServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__ == "__main__":
    os.umask(0o077)
    ConfigServer(("127.0.0.1", PORT), ConfigHandler).serve_forever()
