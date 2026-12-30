import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

import yaml
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("configure", ROOT / "hermes_agent/configure.py")
C = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(C)


class ConfigurationTests(unittest.TestCase):
    def test_default_closes_ports_and_keeps_mcp_entry_disabled(self):
        config, env, _ = C.configure({}, {})
        self.assertFalse(config["webapp"]["enabled"])
        self.assertFalse(config["gateway"]["api_server"]["enabled"])
        self.assertFalse(config["mcp_servers"]["homeassistant"]["enabled"])
        self.assertEqual(env["API_SERVER_ENABLED"], "false")
        self.assertIsNone(env["HA_MCP_TOKEN"])

    def test_mcp_uses_env_reference_not_secret(self):
        token = "token-" + "x" * 50
        config, env, _ = C.configure({"mcp_token": token}, {"mcp_servers": {"another": {"url": "https://example.com/mcp"}}})
        self.assertTrue(config["mcp_servers"]["homeassistant"]["enabled"])
        self.assertEqual(config["mcp_servers"]["homeassistant"]["headers"]["Authorization"], "Bearer ${env:HA_MCP_TOKEN}")
        self.assertNotIn(token, yaml.safe_dump(config))
        self.assertEqual(env["HA_MCP_TOKEN"], token)
        self.assertIn("another", config["mcp_servers"])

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
                       "desktop_password": "X" * 20, "mcp_token": "T" * 30}
            (data / "options.json").write_text(json.dumps(options))
            C.main(data)
            config = yaml.safe_load((data / "config.yaml").read_text())
            self.assertEqual(config["terminal"]["backend"], "local")
            self.assertIn("other", config["mcp_servers"])
            self.assertEqual(dotenv_values(data / ".env")["HA_MCP_TOKEN"], "T" * 30)
            (data / "options.json").write_text("{}")
            C.main(data)
            env = dotenv_values(data / ".env")
            self.assertEqual(env["UNRELATED"], "preserve")
            self.assertNotIn("HA_MCP_TOKEN", env)
            self.assertNotIn("HERMES_DASHBOARD_BASIC_AUTH_PASSWORD", env)
            self.assertEqual((data / ".env").stat().st_mode & 0o777, 0o600)

    def test_manifest(self):
        conf = yaml.safe_load((ROOT / "hermes_agent/config.yaml").read_text())
        for key in ("name", "description", "version", "slug", "arch"):
            self.assertIn(key, conf)
        self.assertEqual(set(conf["arch"]), {"amd64", "aarch64"})
        self.assertTrue(all(value is None for value in conf["ports"].values()))
        self.assertFalse(conf["init"])
        self.assertTrue(set(conf["options"]).issubset(conf["schema"]))
        C.configure(conf["options"], {})


if __name__ == "__main__":
    unittest.main()
