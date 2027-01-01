import importlib.util
import io
import json
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

import yaml
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("configure", ROOT / "hermes_agent/configure.py")
C = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(C)
sys.modules["configure"] = C
UI_SPEC = importlib.util.spec_from_file_location("config_ui", ROOT / "hermes_agent/config_ui.py")
UI = importlib.util.module_from_spec(UI_SPEC)
UI_SPEC.loader.exec_module(UI)
PREPARE_SPEC = importlib.util.spec_from_file_location(
    "prepare_native_ha", ROOT / "hermes_agent/prepare_native_ha.py")
PREPARE = importlib.util.module_from_spec(PREPARE_SPEC)
PREPARE_SPEC.loader.exec_module(PREPARE)


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        supervisor = patch.dict("os.environ", {"SUPERVISOR_TOKEN": "S" * 40})
        supervisor.start()
        self.addCleanup(supervisor.stop)
        options = patch.object(UI, "supervisor_options", return_value={"reconfigure": False})
        options.start()
        self.addCleanup(options.stop)

    def test_defaults_enable_native_tools_but_not_mcp(self):
        config, env, _ = C.configure({}, {})
        self.assertFalse(config["webapp"]["enabled"])
        self.assertFalse(config["gateway"]["api_server"]["enabled"])
        self.assertNotIn("homeassistant", config.get("mcp_servers", {}))
        self.assertIn("homeassistant", config["platform_toolsets"]["cli"])
        self.assertEqual(env["API_SERVER_ENABLED"], "false")
        self.assertIsNone(env["HA_MCP_TOKEN"])

    def test_mcp_fallback_only_uses_local_proxy(self):
        config, env, _ = C.configure({"mcp_enabled": True, "mcp_url": "http://homeassistant:8123/api/mcp"}, {})
        self.assertEqual(config["mcp_servers"]["homeassistant"]["url"], C.NATIVE_HA_URL + "/api/mcp")
        self.assertEqual(env["HA_MCP_TOKEN"], "S" * 40)
        config, env, messages = C.configure({"mcp_enabled": True, "mcp_url": "https://example.com/api/mcp"}, {})
        self.assertNotIn("homeassistant", config.get("mcp_servers", {}))
        self.assertIsNone(env["HA_MCP_TOKEN"])
        self.assertIn("requires mcp_token", " ".join(messages))
        token = "T" * 40
        config, env, _ = C.configure({"mcp_enabled": True, "mcp_url": "https://example.com/api/mcp", "mcp_token": token}, {})
        self.assertEqual(config["mcp_servers"]["homeassistant"]["url"], "https://example.com/api/mcp")
        self.assertEqual(env["HA_MCP_TOKEN"], token)
        config, env, _ = C.configure({"mcp_enabled": False}, {"mcp_servers": {
            "homeassistant": {"enabled": True}, "other": {"url": "https://example.com"}
        }})
        self.assertNotIn("homeassistant", config["mcp_servers"])
        self.assertIn("other", config["mcp_servers"])
        self.assertIsNone(env["HA_MCP_TOKEN"])
        with patch.dict("os.environ", {}, clear=True), self.assertRaisesRegex(C.ConfigurationError, "SUPERVISOR_TOKEN"):
            C.configure({}, {})

    def test_native_toolset_is_selected_without_disabling_other_toolsets(self):
        original = {
            "platform_toolsets": {"cli": ["custom"], "telegram": ["other"]},
            "agent": {"disabled_toolsets": ["homeassistant", "hermes-homeassistant", "unrelated"]},
        }
        config, _, _ = C.configure({}, original)
        self.assertEqual(config["platform_toolsets"], {"cli": ["custom", "homeassistant"], "telegram": ["other"]})
        self.assertEqual(config["agent"]["disabled_toolsets"], ["unrelated"])
        C.configure({}, config)
        self.assertEqual(config["platform_toolsets"]["cli"], ["custom", "homeassistant"])
        config, _, _ = C.configure({}, {"platform_toolsets": {"cli": "['custom']"},
                                      "agent": {"disabled_toolsets": "['homeassistant', 'other']"}})
        self.assertEqual(config["platform_toolsets"]["cli"], ["custom", "homeassistant"])
        self.assertEqual(config["agent"]["disabled_toolsets"], ["other"])
        settings = C.default_ui_settings()
        settings["homeassistant_enabled"] = False
        config, env, _ = C.configure({}, {"platform_toolsets": {"cli": ["custom", "homeassistant"]},
                                          "platforms": {"homeassistant": {"enabled": True}, "other": {}}}, settings)
        self.assertEqual(config["platform_toolsets"]["cli"], ["custom"])
        self.assertNotIn("homeassistant", config["platforms"])
        self.assertIn("other", config["platforms"])
        self.assertIsNone(env["HASS_TOKEN"])
        with self.assertRaisesRegex(C.ConfigurationError, "platform_toolsets.cli"):
            C.configure({}, {"platform_toolsets": {"cli": "not a list"}})

    def test_startup_clears_pending_restart_after_applying_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "options.json").write_text("{}")
            pending = data / C.RESTART_PENDING_FILE
            pending.touch()
            C.main(data)
            self.assertFalse(pending.exists())

    def test_legacy_supervisor_options_are_migrated_without_losing_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "options.json").write_text('{"reconfigure": false}')
            (data / C.UI_SETTINGS_FILE).write_text(json.dumps({"cli_enabled": True, "homeassistant_enabled": True}))
            (data / ".env").write_text(
                f"HA_MCP_TOKEN={'M' * 32}\nAPI_SERVER_KEY={'A' * 32}\nOPENROUTER_API_KEY=provider-secret\n"
            )
            legacy = {
                "mcp_enabled": True, "mcp_url": "https://ha.example/api/mcp",
                "mcp_token": "!secret mcp", "api_enabled": True, "api_key": "!secret api",
                "model_provider": "openrouter", "model_name": "example/model",
                "model_api_key": "!secret provider", "reconfigure": False,
            }
            with patch.object(C, "supervisor_options", return_value=legacy), \
                 patch.object(C, "cleanup_legacy_options") as cleanup:
                C.main(data)
                cleanup.assert_called_once()
            saved = C.load_ui_settings(data, {})
            self.assertTrue(saved["setup_complete"])
            self.assertTrue(saved["mcp_enabled"])
            self.assertEqual(saved["mcp_token"], "M" * 32)
            self.assertEqual(saved["api_key"], "A" * 32)
            self.assertEqual(saved["model_api_key"], "provider-secret")
            self.assertEqual(saved["model_name"], "example/model")
            config = yaml.safe_load((data / "config.yaml").read_text())
            self.assertEqual(config["mcp_servers"]["homeassistant"]["url"], "https://ha.example/api/mcp")
            self.assertTrue(config["gateway"]["api_server"]["enabled"])
            with patch.object(C, "supervisor_options", side_effect=AssertionError("migration repeated")):
                C.main(data)

    def test_cleanup_removes_old_supervisor_options_without_changing_switch(self):
        body = io.BytesIO(b'{"result":"ok"}')
        with patch.object(C, "supervisor_options", return_value={"mcp_enabled": True, "reconfigure": True}), \
             patch.object(C, "urlopen", return_value=body) as request:
            C.cleanup_legacy_options()
            sent = request.call_args.args[0]
            self.assertEqual(sent.full_url, "http://supervisor/addons/self/options")
            self.assertEqual(json.loads(sent.data), {"options": {"reconfigure": True}})
            self.assertEqual(sent.get_header("Authorization"), "Bearer " + "S" * 40)

    def test_migration_recovers_active_settings_when_old_supervisor_options_are_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / ".env").write_text(f"HA_MCP_TOKEN={'M' * 32}\nAPI_SERVER_KEY={'A' * 32}\n")
            config = {
                "mcp_servers": {"homeassistant": {"enabled": True, "url": "https://ha.example/api/mcp"}},
                "gateway": {"api_server": {"enabled": True}},
            }
            with patch.object(C, "supervisor_options", return_value={"reconfigure": False}):
                settings, unresolved = C.migrate_legacy_options(data, {}, config)
            self.assertFalse(unresolved)
            self.assertTrue(settings["mcp_enabled"])
            self.assertEqual(settings["mcp_token"], "M" * 32)
            self.assertTrue(settings["api_enabled"])
            self.assertEqual(settings["api_key"], "A" * 32)

    def test_unavailable_legacy_secret_requires_explicit_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "options.json").write_text("{}")
            (data / C.UI_SETTINGS_FILE).write_text('{"cli_enabled":true}')
            legacy = {"api_enabled": True, "api_key": "!secret old_api_key"}
            with patch.object(C, "supervisor_options", return_value=legacy), \
                 patch.object(C, "cleanup_legacy_options") as cleanup, \
                 patch("sys.stderr", new_callable=io.StringIO) as stderr:
                C.main(data)
                cleanup.assert_not_called()
                self.assertIn("API disabled", stderr.getvalue())
            settings = C.load_ui_settings(data, {})
            self.assertFalse(settings["setup_complete"])
            self.assertEqual(settings["migration_unresolved"], ["api_key"])
            self.assertFalse(yaml.safe_load((data / "config.yaml").read_text())["gateway"]["api_server"]["enabled"])
            with self.assertRaisesRegex(C.ConfigurationError, "Re-enter or clear"):
                C.normalize_ui_settings({}, settings)
            resolved = C.normalize_ui_settings({"api_enabled": False, "clear_api_key": True}, settings)
            self.assertEqual(resolved["migration_unresolved"], [])
            C.save_ui_settings(data, resolved)
            with patch.object(C, "cleanup_legacy_options") as cleanup:
                C.main(data)
                cleanup.assert_called_once()

    def test_cleanup_failure_is_reported_and_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "options.json").write_text("{}")
            settings = C.default_ui_settings()
            settings["legacy_cleanup_pending"] = True
            C.save_ui_settings(data, settings)
            with patch.object(C, "cleanup_legacy_options", side_effect=C.ConfigurationError("unavailable")), \
                 patch("sys.stderr", new_callable=io.StringIO) as stderr:
                C.main(data)
                self.assertIn("Will retry", stderr.getvalue())
            self.assertTrue(C.load_ui_settings(data, {})["legacy_cleanup_pending"])
            with patch.object(C, "cleanup_legacy_options") as cleanup:
                C.main(data)
                cleanup.assert_called_once()
            self.assertFalse(C.load_ui_settings(data, {})["legacy_cleanup_pending"])

    def test_ui_validates_moved_options_and_preserves_or_clears_secrets(self):
        current = C.default_ui_settings()
        current.update(mcp_enabled=True, mcp_token="M" * 32, api_key="A" * 32,
                       model_provider="openrouter", model_name="model", model_api_key="secret")
        settings = C.normalize_ui_settings({"mcp_token": "", "api_key": ""}, current)
        self.assertEqual(settings["mcp_token"], "M" * 32)
        self.assertEqual(settings["api_key"], "A" * 32)
        settings = C.normalize_ui_settings({"clear_mcp_token": True, "clear_api_key": True}, current)
        self.assertEqual(settings["mcp_token"], "")
        self.assertEqual(settings["api_key"], "")
        settings = C.normalize_ui_settings({"model_provider": "gemini", "model_name": "other"}, current)
        self.assertEqual(settings["model_api_key"], "")
        with self.assertRaisesRegex(C.ConfigurationError, "custom MCP URL"):
            C.normalize_ui_settings({"mcp_url": "https://other.example/mcp", "clear_mcp_token": True}, current)
        settings = C.normalize_ui_settings({"mcp_enabled": False, "mcp_url": "invalid"}, current)
        config, _, _ = C.configure({}, {"mcp_servers": {"homeassistant": {}}}, settings)
        self.assertNotIn("homeassistant", config["mcp_servers"])
        with self.assertRaisesRegex(C.ConfigurationError, "api_key"):
            C.normalize_ui_settings({"api_enabled": True, "clear_api_key": True}, current)

    def test_mcp_uses_env_reference_not_secret(self):
        token = "token-" + "x" * 50
        config, env, _ = C.configure({"mcp_enabled": True, "mcp_token": token}, {"mcp_servers": {"another": {"url": "https://example.com/mcp"}}})
        self.assertTrue(config["mcp_servers"]["homeassistant"]["enabled"])
        self.assertEqual(config["mcp_servers"]["homeassistant"]["headers"]["Authorization"], "Bearer ${env:HA_MCP_TOKEN}")
        self.assertNotIn(token, yaml.safe_dump(config))
        self.assertEqual(env["HA_MCP_TOKEN"], token)
        self.assertIn("another", config["mcp_servers"])

    def test_native_homeassistant_tools_use_supervisor_without_mcp_token(self):
        token = "token-" + "x" * 50
        config, env, _ = C.configure({"mcp_token": token}, {})
        self.assertEqual(env["HASS_TOKEN"], "S" * 40)
        self.assertEqual(env["HASS_URL"], "http://127.0.0.1:8096")
        self.assertFalse(config["platforms"]["homeassistant"]["enabled"])
        _, env, _ = C.configure({}, {})
        self.assertEqual(env["HASS_TOKEN"], "S" * 40)
        settings = C.default_ui_settings()
        settings["homeassistant_enabled"] = False
        _, env, _ = C.configure({}, {}, settings)
        self.assertIsNone(env["HASS_TOKEN"])
        self.assertIsNone(env["HASS_URL"])
        with patch.dict("os.environ", {}, clear=True), self.assertRaisesRegex(C.ConfigurationError, "SUPERVISOR_TOKEN"):
            C.configure({}, {})

    def test_native_plugin_is_installed_before_launch_and_reused(self):
        enabled = {"name": "homeassistant", "status": "enabled", "removed": None}
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(PREPARE, "DATA", Path(tmp)), \
             patch.object(PREPARE, "load_dotenv"), \
             patch.dict("os.environ", {"HASS_TOKEN": "S" * 40}), \
             patch.object(PREPARE, "plugin_status", side_effect=[None, enabled, enabled, enabled]), \
             patch.object(PREPARE, "run_hermes") as run:
            PREPARE.prepare_native_ha()
            PREPARE.prepare_native_ha()
            run.assert_called_once_with("plugins", "install", "homeassistant", "--enable", "--yes-deps")

    def test_native_plugin_enablement_and_failures_are_explicit(self):
        disabled = {"name": "homeassistant", "status": "disabled", "removed": None}
        enabled = {**disabled, "status": "enabled"}
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(PREPARE, "DATA", Path(tmp)), \
             patch.object(PREPARE, "load_dotenv"), \
             patch.dict("os.environ", {"HASS_TOKEN": "S" * 40}), \
             patch.object(PREPARE, "run_hermes") as run:
            with patch.object(PREPARE, "plugin_status", side_effect=[disabled, enabled]):
                PREPARE.prepare_native_ha()
            run.assert_called_once_with("plugins", "enable", "homeassistant")
            with patch.object(PREPARE, "plugin_status", side_effect=[None, None]):
                with self.assertRaisesRegex(ValueError, "not enabled"):
                    PREPARE.prepare_native_ha()
            with patch.object(PREPARE, "plugin_status", return_value={**disabled, "removed": "revoked"}):
                with self.assertRaisesRegex(ValueError, "removed"):
                    PREPARE.prepare_native_ha()

    def test_native_plugin_is_disabled_without_token(self):
        enabled = {"name": "homeassistant", "status": "enabled", "removed": None}
        disabled = {**enabled, "status": "disabled"}
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(PREPARE, "DATA", Path(tmp)), \
             patch.object(PREPARE, "load_dotenv"), \
             patch.dict("os.environ", {}, clear=True), \
             patch.object(PREPARE, "plugin_status", side_effect=[enabled, disabled]), \
             patch.object(PREPARE, "run_hermes") as run:
            PREPARE.prepare_native_ha()
            run.assert_called_once_with("plugins", "disable", "homeassistant")

    def test_native_plugin_preparation_serializes_gateway_and_cli(self):
        state = {"plugin": None}
        enabled = {"name": "homeassistant", "status": "enabled", "removed": None}
        errors = []
        barrier = threading.Barrier(2)

        def prepare():
            try:
                barrier.wait()
                PREPARE.prepare_native_ha()
            except Exception as exc:
                errors.append(exc)

        def install(*_args):
            state["plugin"] = enabled

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(PREPARE, "DATA", Path(tmp)), \
             patch.object(PREPARE, "load_dotenv"), \
             patch.dict("os.environ", {"HASS_TOKEN": "S" * 40}), \
             patch.object(PREPARE, "plugin_status", side_effect=lambda: state["plugin"]), \
             patch.object(PREPARE, "run_hermes", side_effect=install) as run:
            threads = [threading.Thread(target=prepare) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertFalse(errors)
            run.assert_called_once_with("plugins", "install", "homeassistant", "--enable", "--yes-deps")

    def test_native_homeassistant_events_need_a_filter(self):
        token = "token-" + "x" * 50
        settings = C.default_ui_settings()
        settings.update(watch_events=True)
        with self.assertRaises(C.ConfigurationError):
            C.configure({"mcp_token": token}, {}, settings)

        settings["watch_domains"] = ["binary_sensor"]
        config, env, _ = C.configure(
            {"mcp_token": token}, {"platforms": {"homeassistant": {"extra": {"watch_all": True}}}}, settings)
        self.assertEqual(env["HASS_TOKEN"], "S" * 40)
        self.assertTrue(config["platforms"]["homeassistant"]["enabled"])
        self.assertEqual(
            config["platforms"]["homeassistant"]["extra"]["watch_domains"],
            ["binary_sensor"],
        )
        self.assertFalse(config["platforms"]["homeassistant"]["extra"]["watch_all"])
        config, _, _ = C.configure({}, {}, settings)
        self.assertTrue(config["platforms"]["homeassistant"]["enabled"])

    def test_ui_settings_validate_and_store_secrets_privately(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            settings = C.normalize_ui_settings({
                "desktop_enabled": True,
                "desktop_public_url": "http://ha.local:9120",
                "desktop_password": "P" * 20,
            }, C.default_ui_settings())
            C.save_ui_settings(data, settings)
            path = data / C.UI_SETTINGS_FILE
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(C.load_ui_settings(data, {})["desktop_password"], "P" * 20)

        with self.assertRaises(C.ConfigurationError):
            C.normalize_ui_settings({
                "desktop_enabled": True,
                "desktop_public_url": "http://ha.local:9120",
            }, C.default_ui_settings())

    def test_old_native_url_is_migrated_without_losing_filters(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            settings = C.default_ui_settings()
            settings.update(ha_url="https://old.example", watch_events=True,
                            watch_domains=["light"], watch_entities=["sensor.legacy"])
            C.save_ui_settings(data, settings)
            loaded = C.load_ui_settings(data, {})
            self.assertNotIn("ha_url", loaded)
            config, env, _ = C.configure({}, {"platforms": {"homeassistant": {"token": "old"}}}, loaded)
            self.assertEqual(env["HASS_URL"], C.NATIVE_HA_URL)
            self.assertNotIn("token", config["platforms"]["homeassistant"])
            self.assertEqual(config["platforms"]["homeassistant"]["extra"]["watch_entities"], ["sensor.legacy"])

    def test_domain_discovery_uses_supervisor_and_reports_errors(self):
        body = json.dumps([
            {"entity_id": "sensor.temperature"},
            {"entity_id": "light.office"},
            {"entity_id": "sensor.humidity"},
        ]).encode()
        with patch.object(UI, "urlopen", return_value=io.BytesIO(body)) as request:
            self.assertEqual(UI.homeassistant_domains(), ["light", "sensor"])
            sent = request.call_args.args[0]
            self.assertEqual(sent.full_url, UI.SUPERVISOR_STATES_URL)
            self.assertEqual(sent.get_header("Authorization"), "Bearer " + "S" * 40)
        with patch.object(UI, "urlopen", return_value=io.BytesIO(b"{}")):
            with self.assertRaisesRegex(C.ConfigurationError, "invalid state list"):
                UI.homeassistant_domains()
        with patch.object(UI, "urlopen", side_effect=UI.URLError("offline")):
            with self.assertRaisesRegex(C.ConfigurationError, "Could not load"):
                UI.homeassistant_domains()

    def test_supervisor_options_are_authenticated_and_errors_are_explicit(self):
        body = io.BytesIO(b'{"result":"ok","data":{"options":{"reconfigure":true}}}')
        with patch.object(C, "urlopen", return_value=body) as request:
            self.assertEqual(C.supervisor_options(), {"reconfigure": True})
            self.assertEqual(request.call_args.args[0].get_header("Authorization"), "Bearer " + "S" * 40)
        with patch.object(C, "urlopen", side_effect=C.URLError("offline")):
            with self.assertRaisesRegex(C.ConfigurationError, "Supervisor"):
                C.supervisor_options()

    def test_gateway_must_publish_ready_before_cli_opens(self):
        socket = types.ModuleType("gateway.control_socket")
        gateway = types.ModuleType("gateway")
        with patch.dict(sys.modules, {"gateway": gateway, "gateway.control_socket": socket}):
            for result, expected in ((None, False), ({"state": "starting"}, False),
                                     ({"state": "draining"}, False), ({"state": "ready"}, True)):
                with self.subTest(result=result), patch.object(socket, "identify_gateway", return_value=result, create=True):
                    self.assertEqual(UI.gateway_ready(), expected)

    def test_setup_redirect_and_reconfigure_from_app_or_supervisor(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(UI, "DATA", Path(tmp)):
            server = UI.ConfigServer(("127.0.0.1", 0), UI.ConfigHandler)
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}/"
            switch = {"reconfigure": False}

            def post(path, payload=None):
                body = json.dumps(payload).encode() if payload is not None else b""
                with urlopen(Request(base + path, data=body, method="POST")) as response:
                    return json.load(response)

            def page(path=""):
                with urlopen(base + path) as response:
                    return response.read().decode()

            try:
                with patch.object(UI, "supervisor_options", side_effect=lambda: dict(switch)):
                    self.assertIn("Hermes Agent settings", page())
                    self.assertFalse(post("api/settings", {})["restart_required"])
                    self.assertIn('<iframe src="cli/"', page())
                    self.assertIn('<iframe src="cli/"', page("terminal"))
                    post("api/reconfigure")
                    self.assertIn("Hermes Agent settings", page("terminal"))
                    self.assertTrue(post("api/settings", {"mcp_enabled": True})["restart_required"])
                    self.assertIn("Hermes Agent settings", page())
                    (Path(tmp) / C.RESTART_PENDING_FILE).unlink()
                    self.assertIn('<iframe src="cli/"', page())
                    switch["reconfigure"] = True
                    self.assertIn("Hermes Agent settings", page("terminal"))
                    post("api/settings", {})
                    self.assertIn('<iframe src="cli/"', page())
                    switch["reconfigure"] = False
                    self.assertIn("Hermes Agent settings", page())
            finally:
                server.shutdown()
                thread.join()
                server.server_close()

    def test_saving_setup_acknowledges_switch_changed_while_page_was_open(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(UI, "DATA", Path(tmp)):
            server = UI.ConfigServer(("127.0.0.1", 0), UI.ConfigHandler)
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}/"
            switch = {"reconfigure": False}
            try:
                with patch.object(UI, "supervisor_options", side_effect=lambda: dict(switch)):
                    with urlopen(base) as response:
                        self.assertIn(b"Hermes Agent settings", response.read())
                    request = Request(base + "api/settings", data=b"{}", method="POST")
                    with patch.object(UI, "supervisor_options", side_effect=C.ConfigurationError("Supervisor unavailable")):
                        with self.assertRaises(HTTPError) as response:
                            urlopen(request)
                        self.assertEqual(json.load(response.exception)["error"], "Supervisor unavailable")
                        response.exception.close()
                    self.assertFalse(C.load_ui_settings(Path(tmp), {})["setup_complete"])
                    switch["reconfigure"] = True
                    with urlopen(request) as response:
                        self.assertFalse(json.load(response)["restart_required"])
                    with urlopen(base) as response:
                        self.assertIn(b'<iframe src="cli/"', response.read())
                    saved = C.load_ui_settings(Path(tmp), {})
                    self.assertTrue(saved["setup_complete"])
                    self.assertTrue(saved["reconfigure_seen"])
                    switch["reconfigure"] = False
                    with urlopen(base) as response:
                        self.assertIn(b"Hermes Agent settings", response.read())
            finally:
                server.shutdown()
                thread.join()
                server.server_close()

    def test_config_ui_is_ingress_only_and_does_not_return_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            C.save_ui_settings(data, C.default_ui_settings())
            server = UI.ConfigServer(("127.0.0.1", 0), UI.ConfigHandler)
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            old_data, old_proxy = UI.DATA, UI.REVERSE_PROXY_IP
            UI.DATA = data
            UI.REVERSE_PROXY_IP = "172.30.32.2"
            try:
                url = f"http://127.0.0.1:{server.server_port}/api/settings"
                with self.assertRaises(HTTPError) as response:
                    urlopen(url)
                self.assertEqual(response.exception.code, 403)
                response.exception.close()

                UI.REVERSE_PROXY_IP = "127.0.0.1"
                with urlopen(url) as response:
                    settings = json.load(response)
                self.assertNotIn("desktop_password", settings)
                self.assertFalse(settings["has_desktop_password"])
                self.assertFalse(settings["setup_complete"])
                with self.assertRaises(HTTPError) as response:
                    urlopen(url.rsplit("/", 1)[0] + "/cli-enabled")
                self.assertEqual(response.exception.code, 403)
                response.exception.close()

                request = Request(url, data=json.dumps({
                    "desktop_enabled": True,
                    "desktop_public_url": "http://ha.local:9120",
                    "desktop_username": "agent-user",
                    "desktop_password": "P" * 20,
                    "mcp_enabled": True,
                    "mcp_token": "T" * 32,
                }).encode(), headers={"Content-Type": "application/json"}, method="POST")
                with urlopen(request) as response:
                    self.assertEqual(json.load(response)["restart_required"], True)
                with urlopen(url) as response:
                    settings = json.load(response)
                self.assertTrue(settings["has_desktop_password"])
                self.assertNotIn("desktop_password", settings)
                self.assertNotIn("mcp_token", settings)
                self.assertTrue(settings["has_mcp_token"])
                self.assertEqual(settings["desktop_username"], "agent-user")
                (data / C.RESTART_PENDING_FILE).unlink()
                with urlopen(url.rsplit("/", 1)[0] + "/cli-enabled") as response:
                    self.assertEqual(response.status, 204)
                with patch.object(UI, "homeassistant_domains", return_value=["light", "sensor"]):
                    with urlopen(url.rsplit("/", 1)[0] + "/domains") as response:
                        self.assertEqual(json.load(response), {"domains": ["light", "sensor"]})
                with patch.object(UI, "homeassistant_domains", side_effect=C.ConfigurationError("Connection failed.")):
                    with self.assertRaises(HTTPError) as response:
                        urlopen(url.rsplit("/", 1)[0] + "/domains")
                    self.assertEqual(response.exception.code, 502)
                    self.assertEqual(json.load(response.exception)["error"], "Connection failed.")
                    response.exception.close()
            finally:
                UI.DATA, UI.REVERSE_PROXY_IP = old_data, old_proxy
                server.shutdown()
                thread.join()
                server.server_close()

    def test_ui_restart_failure_can_be_retried_and_pending_survives_ui_restart(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(UI, "DATA", Path(tmp)):
            server = UI.ConfigServer(("127.0.0.1", 0), UI.ConfigHandler)
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}/api/"
            original_restart = UI.restart_addon
            completed = threading.Event()

            def restart_and_signal(instance):
                try:
                    original_restart(instance)
                finally:
                    completed.set()

            def post(path, payload=None):
                body = json.dumps(payload).encode() if payload is not None else b""
                with urlopen(Request(base + path, data=body, method="POST")) as response:
                    return json.load(response)

            try:
                self.assertFalse(post("settings", {})["restart_required"])
                self.assertTrue(post("settings", {"homeassistant_enabled": False})["restart_required"])
                self.assertTrue(post("settings", {})["restart_required"])
                replacement = UI.ConfigServer(("127.0.0.1", 0), UI.ConfigHandler)
                self.assertEqual(replacement.boot_id, server.boot_id)
                replacement.server_close()
                error = HTTPError(UI.SUPERVISOR_RESTART_URL, 403, "Forbidden", {}, None)
                with patch.object(UI, "urlopen", side_effect=error), \
                     patch.object(UI, "restart_addon", side_effect=restart_and_signal):
                    self.assertEqual(post("restart")["boot_id"], server.boot_id)
                    self.assertTrue(completed.wait(2))
                with patch.object(UI, "gateway_ready", return_value=True):
                    with urlopen(base + "status") as response:
                        status = json.load(response)
                self.assertTrue(status["gateway_ready"])
                self.assertIn("HTTP 403", status["restart_error"])
                self.assertTrue(post("settings", {})["restart_required"])
                completed.clear()
                with patch.object(UI, "urlopen", return_value=io.BytesIO(b"")) as request, \
                     patch.object(UI, "restart_addon", side_effect=restart_and_signal):
                    self.assertEqual(post("restart")["boot_id"], server.boot_id)
                    self.assertTrue(completed.wait(2))
                    sent = request.call_args.args[0]
                    self.assertEqual(sent.full_url, UI.SUPERVISOR_RESTART_URL)
                    self.assertEqual(sent.get_header("Authorization"), "Bearer " + "S" * 40)
                with patch.object(UI.time, "monotonic", return_value=server.restart_started + 120), \
                     patch.object(UI, "gateway_ready", return_value=True):
                    with urlopen(base + "status") as response:
                        self.assertIn("Save again", json.load(response)["restart_error"])
                    self.assertTrue(post("settings", {})["restart_required"])
            finally:
                server.shutdown()
                thread.join()
                server.server_close()

    def test_desktop_requires_auth_and_public_url(self):
        for options in (
            {"desktop_enabled": True},
            {"desktop_enabled": True, "desktop_public_url": "http://ha.local:9120"},
            {"desktop_enabled": True, "desktop_auth": "token", "desktop_public_url": "https://ha.local"},
            {"desktop_enabled": True, "desktop_auth": "nous", "desktop_public_url": "http://ha.local", "nous_oauth_client_id": "agent:123"},
        ):
            with self.subTest(options=options), self.assertRaises(C.ConfigurationError):
                C.configure(options, {})

    def test_lan_basic(self):
        config, env, _ = C.configure({"desktop_enabled": True,
            "desktop_public_url": "http://ha.local:9120",
            "desktop_password": "P" * 20, "trusted_proxies": ["192.168.10.10"]}, {})
        self.assertEqual(config["webapp"]["host"], "0.0.0.0")
        self.assertEqual(config["webapp"]["port"], 9120)
        self.assertEqual(config["dashboard"]["trusted_proxies"], ["192.168.10.10/32"])
        self.assertEqual(env["HERMES_DASHBOARD_BASIC_AUTH_USERNAME"], "hermes")

    def test_token_and_nous_and_oidc(self):
        cases = [
            ("token", {"desktop_session_token": "x" * 64}, "HERMES_DASHBOARD_SESSION_TOKEN"),
            ("nous", {"nous_oauth_client_id": "agent:custom"}, "HERMES_DASHBOARD_OAUTH_CLIENT_ID"),
            ("oidc", {"oidc_issuer": "https://id.example/realms/home", "oidc_client_id": "hermes"}, "HERMES_DASHBOARD_OIDC_CLIENT_ID"),
        ]
        for mode, extra, env_key in cases:
            with self.subTest(mode=mode):
                config, env, _ = C.configure({"desktop_enabled": True, "desktop_auth": mode,
                    "desktop_public_url": "https://hermes.example", **extra}, {})
                self.assertTrue(config["webapp"]["enabled"])
                self.assertTrue(env[env_key])

    def test_reject_unsafe_proxy(self):
        for value in ("0.0.0.0/0", "::/0", "*"):
            with self.assertRaises(C.ConfigurationError):
                C.configure({"trusted_proxies": [value]}, {})

    def test_api_key_required(self):
        with self.assertRaises(C.ConfigurationError):
            C.configure({"api_enabled": True}, {})
        conf, env, _ = C.configure({"api_enabled": True, "api_key": "k" * 32}, {})
        self.assertTrue(conf["gateway"]["api_server"]["enabled"])
        self.assertEqual(env["API_SERVER_HOST"], "0.0.0.0")

    def test_model_configuration(self):
        conf, env, _ = C.configure({"model_provider": "custom", "model_name": "my-model",
            "model_base_url": "http://llm.local:11434/v1", "model_api_key": "secret"}, {})
        self.assertEqual(conf["model"]["default"], "my-model")
        self.assertEqual(env["HA_HERMES_CUSTOM_API_KEY"], "secret")
        self.assertEqual(conf["model"]["provider"], "ha-addon-custom")

    def test_persistence_and_secret_rotation(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "config.yaml").write_text("terminal:\n  backend: local\nmcp_servers:\n  other:\n    url: https://other.example/mcp\n")
            (data / ".env").write_text("UNRELATED=preserve\n")
            options = {"desktop_enabled": True, "desktop_public_url": "http://ha.local:9120",
                       "desktop_password": "X" * 20, "mcp_enabled": True, "mcp_token": "T" * 30}
            (data / "options.json").write_text(json.dumps(options))
            C.main(data)
            config = yaml.safe_load((data / "config.yaml").read_text())
            self.assertEqual(config["terminal"]["backend"], "local")
            self.assertIn("other", config["mcp_servers"])
            self.assertEqual(dotenv_values(data / ".env")["HA_MCP_TOKEN"], "T" * 30)
            self.assertTrue((data / C.UI_SETTINGS_FILE).is_file())
            (data / "options.json").write_text("{}")
            C.main(data)
            env = dotenv_values(data / ".env")
            self.assertEqual(env["UNRELATED"], "preserve")
            self.assertEqual(env["HA_MCP_TOKEN"], "T" * 30)
            self.assertEqual(env["HERMES_DASHBOARD_BASIC_AUTH_PASSWORD"], "X" * 20)
            self.assertTrue(yaml.safe_load((data / "config.yaml").read_text())["webapp"]["enabled"])
            self.assertEqual((data / ".env").stat().st_mode & 0o777, 0o600)

    def test_manifest(self):
        conf = yaml.safe_load((ROOT / "hermes_agent/config.yaml").read_text())
        for key in ("name", "description", "version", "slug", "arch"):
            self.assertIn(key, conf)
        self.assertEqual(set(conf["arch"]), {"amd64", "aarch64"})
        self.assertTrue(all(value is None for value in conf["ports"].values()))
        self.assertFalse({"8097/tcp", "8098/tcp", "8099/tcp"} & set(conf["ports"]))
        self.assertFalse(conf["init"])
        self.assertTrue(conf["ingress"])
        self.assertEqual(conf["ingress_port"], 8099)
        self.assertTrue(conf["panel_admin"])
        self.assertTrue(conf["homeassistant_api"])
        self.assertNotIn("desktop_auth", conf["schema"])
        self.assertTrue(set(conf["options"]).issubset(conf["schema"]))
        C.configure(conf["options"], {})


if __name__ == "__main__":
    unittest.main()
