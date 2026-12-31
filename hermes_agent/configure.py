"""Bridge Supervisor options into Hermes' persistent configuration."""
import ast
import ipaddress
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from urllib.parse import urlsplit

import yaml
from dotenv import dotenv_values, set_key, unset_key

DATA = Path("/opt/data")
MODEL_KEYS = {
    "openrouter": "OPENROUTER_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "openai-api": "OPENAI_API_KEY",
    "custom": "HA_HERMES_CUSTOM_API_KEY",
}
UI_SETTINGS_FILE = "hermes-ui-settings.json"
RESTART_PENDING_FILE = ".ha-hermes-restart-pending"
NATIVE_HA_URL = "http://127.0.0.1:8096"
DEFAULT_MCP_URL = "http://homeassistant:8123/api/mcp/assist"
SUPERVISOR_INFO_URL = "http://supervisor/addons/self/info"
MIGRATED_OPTIONS = (
    "mcp_enabled", "mcp_url", "mcp_token", "api_enabled", "api_key",
    "model_provider", "model_name", "model_base_url", "model_api_key",
)


class ConfigurationError(ValueError):
    pass


def obj(parent, key):
    value = parent.setdefault(key, {})
    if not isinstance(value, dict):
        raise ConfigurationError(f"{key} must be a YAML object")
    return value


def opt(options, key, default=""):
    value = options.get(key, default)
    if value is None:
        return default
    return value


def require_secret(value, key, length=24):
    if not isinstance(value, str) or len(value) < length or any(c in value for c in "\r\n\0"):
        raise ConfigurationError(f"{key}: provide a secret with at least {length} characters.")
    return value


def default_ui_settings():
    return {
        "setup_complete": False,
        "reconfigure_seen": False,
        "legacy_cleanup_pending": False,
        "migration_unresolved": [],
        "mcp_enabled": False,
        "mcp_url": DEFAULT_MCP_URL,
        "mcp_token": "",
        "api_enabled": False,
        "api_key": "",
        "model_provider": "",
        "model_name": "",
        "model_base_url": "",
        "model_api_key": "",
        "desktop_enabled": False,
        "desktop_auth": "basic",
        "desktop_public_url": "",
        "desktop_username": "hermes",
        "desktop_password": "",
        "desktop_session_token": "",
        "nous_oauth_client_id": "",
        "oidc_issuer": "",
        "oidc_client_id": "",
        "trusted_proxies": [],
        "homeassistant_enabled": True,
        "watch_events": False,
        "watch_domains": [],
        "watch_entities": [],
    }


def load_ui_settings(data, options):
    path = data / UI_SETTINGS_FILE
    if path.is_file():
        settings = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(settings, dict):
            raise ConfigurationError(f"{UI_SETTINGS_FILE} must be a JSON object.")
        settings.pop("ha_url", None)
        if "setup_complete" not in settings:
            settings["setup_complete"] = settings.get("cli_enabled") is True
        settings.pop("cli_enabled", None)
        settings = {**{key: value for key, value in (options or {}).items()
                       if key in MIGRATED_OPTIONS}, **settings}
    else:
        options = options or {}
        settings = {
            key: value for key, value in options.items()
            if key in default_ui_settings()
        }
    return {**default_ui_settings(), **settings}


def supervisor_options():
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        raise ConfigurationError("Supervisor token is unavailable.")
    request = Request(SUPERVISOR_INFO_URL, headers={"Authorization": f"Bearer {token}"})
    try:
        with urlopen(request, timeout=10) as response:
            result = json.load(response)
    except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ConfigurationError("Could not read app options from the Supervisor.") from exc
    if not isinstance(result, dict) or result.get("result") != "ok" or not isinstance(result.get("data"), dict):
        raise ConfigurationError("Supervisor returned invalid app information.")
    options = result["data"].get("options")
    if not isinstance(options, dict):
        raise ConfigurationError("Supervisor returned invalid app options.")
    return options


def migrate_legacy_options(data, options, config):
    legacy = {**supervisor_options(), **options}
    unresolved = []
    old_env = dotenv_values(data / ".env") if (data / ".env").exists() else {}
    old_mcp = config.get("mcp_servers", {}).get("homeassistant", {})
    if isinstance(old_mcp, dict):
        if "mcp_enabled" not in legacy:
            legacy["mcp_enabled"] = bool(old_mcp.get("enabled"))
        if "mcp_url" not in legacy:
            url = old_mcp.get("url", DEFAULT_MCP_URL)
            legacy["mcp_url"] = url.replace(NATIVE_HA_URL, "http://homeassistant:8123", 1)
        if ("mcp_token" not in legacy and old_mcp.get("enabled")
                and not old_mcp.get("url", "").startswith(NATIVE_HA_URL)
                and old_env.get("HA_MCP_TOKEN")):
            legacy["mcp_token"] = old_env["HA_MCP_TOKEN"]
    old_api = config.get("gateway", {}).get("api_server", {})
    if isinstance(old_api, dict) and "api_enabled" not in legacy:
        legacy["api_enabled"] = bool(old_api.get("enabled"))
    if "api_key" not in legacy and old_env.get("API_SERVER_KEY"):
        legacy["api_key"] = old_env["API_SERVER_KEY"]
    model = config.get("model", {})
    if not isinstance(model, dict):
        model = {}
    resolved = {
        "mcp_enabled": old_mcp.get("enabled") if isinstance(old_mcp, dict) else None,
        "mcp_url": old_mcp.get("url") if isinstance(old_mcp, dict) else None,
        "api_enabled": old_api.get("enabled") if isinstance(old_api, dict) else None,
        "model_provider": model.get("provider"),
        "model_name": model.get("default"),
        "model_base_url": model.get("base_url"),
    }
    if resolved["model_provider"] == "ha-addon-custom":
        resolved["model_provider"] = "custom"
    if isinstance(resolved["mcp_url"], str):
        resolved["mcp_url"] = resolved["mcp_url"].replace(NATIVE_HA_URL, "http://homeassistant:8123", 1)
    for key, value in resolved.items():
        if isinstance(legacy.get(key), str) and legacy[key].startswith("!secret "):
            if value is None:
                raise ConfigurationError(f"Cannot migrate {key}; the resolved value is unavailable.")
            legacy[key] = value
    secret_env = {"mcp_token": "HA_MCP_TOKEN", "api_key": "API_SERVER_KEY",
                  "model_api_key": MODEL_KEYS.get(legacy.get("model_provider", ""))}
    for key, env_key in secret_env.items():
        if isinstance(legacy.get(key), str) and legacy[key].startswith("!secret "):
            if not env_key or not old_env.get(env_key):
                legacy[key] = ""
                unresolved.append(key)
            else:
                legacy[key] = old_env[env_key]
    return legacy, unresolved


def cleanup_legacy_options():
    options = supervisor_options()
    if not any(key in options for key in MIGRATED_OPTIONS):
        return
    switch = options.get("reconfigure", False)
    if not isinstance(switch, bool):
        raise ConfigurationError("Invalid reconfigure switch from the Supervisor.")
    token = os.environ.get("SUPERVISOR_TOKEN")
    request = Request("http://supervisor/addons/self/options",
                      data=json.dumps({"options": {"reconfigure": switch}}).encode(),
                      method="POST", headers={"Authorization": f"Bearer {token}",
                                              "Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=10) as response:
            result = json.load(response)
    except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ConfigurationError("Could not remove migrated Supervisor options.") from exc
    if not isinstance(result, dict) or result.get("result") != "ok":
        raise ConfigurationError("Supervisor rejected removal of migrated options.")


def normalize_ui_settings(payload, current):
    clearable = ("mcp_token", "api_key", "model_api_key")
    allowed = (set(default_ui_settings()) - {
        "setup_complete", "reconfigure_seen", "legacy_cleanup_pending", "migration_unresolved"
    }) | {
        f"clear_{key}" for key in clearable
    }
    if set(payload) - allowed:
        raise ConfigurationError("Unknown configuration option.")

    settings = {**default_ui_settings(), **current}
    for key in ("desktop_enabled", "homeassistant_enabled", "watch_events", "mcp_enabled", "api_enabled"):
        if key in payload:
            if not isinstance(payload[key], bool):
                raise ConfigurationError(f"{key} must be true or false.")
            settings[key] = payload[key]

    string_keys = (
        "desktop_auth", "desktop_public_url", "desktop_username",
        "nous_oauth_client_id", "oidc_issuer", "oidc_client_id",
        "mcp_url", "model_provider", "model_name", "model_base_url",
    )
    for key in string_keys:
        if key in payload:
            value = payload[key]
            if not isinstance(value, str) or len(value) > 2048 or any(c in value for c in "\r\n\0"):
                raise ConfigurationError(f"Invalid {key}.")
            settings[key] = value.strip()

    for key in ("desktop_password", "desktop_session_token", "mcp_token", "api_key", "model_api_key"):
        if key in payload:
            value = payload[key]
            if not isinstance(value, str) or any(c in value for c in "\r\n\0"):
                raise ConfigurationError(f"Invalid {key}.")
            if value:
                settings[key] = value
    for key in clearable:
        clear = payload.get(f"clear_{key}", False)
        if not isinstance(clear, bool):
            raise ConfigurationError(f"Invalid clear_{key}.")
        if key == "model_api_key" and clear and key not in current.get("migration_unresolved", []):
            raise ConfigurationError("Use Hermes provider management to remove a saved provider key.")
        if clear:
            settings[key] = ""
    settings["migration_unresolved"] = [
        key for key in settings["migration_unresolved"]
        if not payload.get(key) and not payload.get(f"clear_{key}", False)
    ]
    if settings["migration_unresolved"]:
        raise ConfigurationError("Re-enter or clear each credential that could not be migrated.")
    if settings["model_provider"] != current.get("model_provider", "") and not payload.get("model_api_key"):
        settings["model_api_key"] = ""

    list_keys = ("trusted_proxies", "watch_domains", "watch_entities")
    for key in list_keys:
        if key in payload:
            value = payload[key]
            if not isinstance(value, list) or len(value) > 128 or any(
                not isinstance(item, str) or len(item) > 255 or any(c in item for c in "\r\n\0")
                for item in value
            ):
                raise ConfigurationError(f"Invalid {key}.")
            settings[key] = [item.strip() for item in value if item.strip()]

    if settings["desktop_auth"] not in ("basic", "token", "nous", "oidc"):
        raise ConfigurationError("Invalid desktop_auth.")
    settings["trusted_proxies"] = validate_proxies(settings["trusted_proxies"])
    if settings["mcp_enabled"]:
        settings["mcp_url"] = validate_url(settings["mcp_url"], "mcp_url")
        if settings["mcp_url"] not in (DEFAULT_MCP_URL, "http://homeassistant:8123/api/mcp") and not settings["mcp_token"]:
            raise ConfigurationError("A custom MCP URL requires a token.")
        if settings["mcp_token"]:
            require_secret(settings["mcp_token"], "mcp_token", 16)
    if settings["api_enabled"]:
        require_secret(settings["api_key"], "api_key")
    provider = settings["model_provider"]
    if provider:
        if provider not in MODEL_KEYS or not settings["model_name"]:
            raise ConfigurationError("Provide a valid model provider and model ID.")
        if provider == "custom" and not settings["model_base_url"]:
            raise ConfigurationError("A base URL is required for a custom model provider.")
        if settings["model_base_url"]:
            settings["model_base_url"] = validate_url(settings["model_base_url"], "model_base_url")
    elif settings["model_name"] or settings["model_base_url"] or settings["model_api_key"]:
        raise ConfigurationError("Select a model provider when setting model options.")

    if settings["watch_events"]:
        domains = settings["watch_domains"]
        entities = settings["watch_entities"]
        if not settings["homeassistant_enabled"]:
            raise ConfigurationError("Enable the native Home Assistant integration before watching events.")
        if not domains and not entities:
            raise ConfigurationError("Choose at least one Home Assistant domain or entity to monitor.")
        if any(not re.fullmatch(r"[a-z0-9_]+", item) for item in domains):
            raise ConfigurationError("Use valid Home Assistant domains in watch_domains.")
        if any(not re.fullmatch(r"[a-z_][a-z0-9_]*\.[a-z0-9_]+", item) for item in entities):
            raise ConfigurationError("Use valid entity IDs in watch_entities.")

    if settings["desktop_enabled"]:
        mode = settings["desktop_auth"]
        settings["desktop_public_url"] = validate_url(
            settings["desktop_public_url"], "desktop_public_url",
            https=mode in ("nous", "oidc"), root=True,
        )
        if mode == "basic":
            username = settings["desktop_username"]
            if not username or any(c in username for c in "\r\n\0"):
                raise ConfigurationError("Invalid desktop_username.")
            require_secret(settings["desktop_password"], "desktop_password", 16)
        elif mode == "token":
            require_secret(settings["desktop_session_token"], "desktop_session_token")
        elif mode == "nous" and not settings["nous_oauth_client_id"]:
            raise ConfigurationError("nous_oauth_client_id is required for nous mode.")
        elif mode == "oidc":
            validate_url(settings["oidc_issuer"], "oidc_issuer", https=True)
            if not settings["oidc_client_id"]:
                raise ConfigurationError("oidc_client_id is required.")

    if settings["desktop_auth"] != "basic":
        settings["desktop_password"] = ""
    if settings["desktop_auth"] != "token":
        settings["desktop_session_token"] = ""
    return settings


def save_ui_settings(data, settings):
    path = data / UI_SETTINGS_FILE
    fd, temp = tempfile.mkstemp(prefix=".ha-hermes-ui-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(settings, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def validate_url(value, key, https=False, root=False):
    try:
        parsed = urlsplit(value)
        valid = (
            parsed.scheme in (["https"] if https else ["http", "https"])
            and parsed.hostname and not parsed.username and not parsed.password
            and not parsed.query and not parsed.fragment
        )
        _ = parsed.port
        if root:
            valid = valid and parsed.path in ("", "/")
    except (TypeError, ValueError):
        valid = False
    if not valid:
        raise ConfigurationError(f"{key}: invalid URL or disallowed scheme.")
    return value.rstrip("/")


def validate_proxies(values):
    result = []
    for value in values:
        try:
            network = ipaddress.ip_network(value, strict=False)
            if network.prefixlen == 0:
                raise ValueError()
            result.append(str(network))
        except ValueError:
            raise ConfigurationError("trusted_proxies: use specific IPs or CIDR subnets, never /0.")
    return result


def enable_native_cli_toolset(config):
    platforms = obj(config, "platform_toolsets")
    selected = platforms.get("cli")
    if selected is None:
        selected = ["hermes-cli"]
    elif isinstance(selected, str):
        try:
            selected = ast.literal_eval(selected)
        except (ValueError, SyntaxError):
            raise ConfigurationError("platform_toolsets.cli must be a list.")
    if not isinstance(selected, list):
        raise ConfigurationError("platform_toolsets.cli must be a list.")
    if "homeassistant" not in selected:
        platforms["cli"] = [*selected, "homeassistant"]

    agent = obj(config, "agent")
    disabled = agent.get("disabled_toolsets")
    if isinstance(disabled, str):
        if disabled.strip().startswith("["):
            try:
                disabled = ast.literal_eval(disabled)
            except (ValueError, SyntaxError):
                raise ConfigurationError("agent.disabled_toolsets must be a list or toolset name.")
        else:
            disabled = [disabled]
    if disabled is not None:
        if not isinstance(disabled, list):
            raise ConfigurationError("agent.disabled_toolsets must be a list or toolset name.")
        agent["disabled_toolsets"] = [
            item for item in disabled if item not in ("homeassistant", "hermes-homeassistant")
        ]


def remove_native_cli_toolset(config):
    platforms = config.get("platform_toolsets")
    if platforms is None:
        return
    if not isinstance(platforms, dict):
        raise ConfigurationError("platform_toolsets must be a YAML object")
    selected = platforms.get("cli")
    if selected is None:
        return
    if isinstance(selected, str):
        try:
            selected = ast.literal_eval(selected)
        except (ValueError, SyntaxError):
            raise ConfigurationError("platform_toolsets.cli must be a list.")
    if not isinstance(selected, list):
        raise ConfigurationError("platform_toolsets.cli must be a list.")
    platforms["cli"] = [item for item in selected if item != "homeassistant"]


def configure(options, config, ui_settings=None, supervisor_token=None):
    """Return modified YAML, env changes and safe status messages."""
    env = {}
    messages = []
    ui_settings = {**default_ui_settings(), **(options if ui_settings is None else ui_settings)}
    # This single entry is owned by the add-on; other MCP servers survive.
    mcp_url = opt(ui_settings, "mcp_url", DEFAULT_MCP_URL)
    mcp_token = opt(ui_settings, "mcp_token")
    if supervisor_token is None:
        supervisor_token = os.environ.get("SUPERVISOR_TOKEN")
    enabled = bool(opt(ui_settings, "mcp_enabled", False))
    if enabled:
        mcp_url = validate_url(mcp_url, "mcp_url")
    if enabled and not mcp_token:
        if mcp_url not in (DEFAULT_MCP_URL, "http://homeassistant:8123/api/mcp"):
            enabled = False
            messages.append("Home Assistant MCP: inactive; a custom mcp_url requires mcp_token.")
        else:
            mcp_url = NATIVE_HA_URL + urlsplit(mcp_url).path
            mcp_token = require_secret(supervisor_token, "SUPERVISOR_TOKEN", 16)
    if enabled:
        obj(config, "mcp_servers")["homeassistant"] = {
            "url": mcp_url, "enabled": True,
            "headers": {"Authorization": "Bearer ${env:HA_MCP_TOKEN}"},
            "sampling": {"enabled": False},
        }
    elif "mcp_servers" in config:
        obj(config, "mcp_servers").pop("homeassistant", None)
    env["HA_MCP_TOKEN"] = require_secret(mcp_token, "mcp_token", 16) if enabled else None
    if enabled:
        messages.append("Home Assistant MCP: configured.")
    elif not messages:
        messages.append("Home Assistant MCP: disabled.")

    native_ha = bool(opt(ui_settings, "homeassistant_enabled", True))
    if native_ha and not supervisor_token:
        raise ConfigurationError("SUPERVISOR_TOKEN is required for the native Home Assistant integration.")
    env["HASS_TOKEN"] = require_secret(supervisor_token, "SUPERVISOR_TOKEN", 16) if native_ha else None
    env["HASS_URL"] = NATIVE_HA_URL if native_ha else None
    watch_events = bool(opt(ui_settings, "watch_events", False) and native_ha)
    if native_ha:
        ha_platform = obj(obj(config, "platforms"), "homeassistant")
        ha_platform["enabled"] = watch_events
        ha_platform.pop("token", None)
    elif "platforms" in config:
        obj(config, "platforms").pop("homeassistant", None)
    if watch_events:
        domains = opt(ui_settings, "watch_domains", [])
        entities = opt(ui_settings, "watch_entities", [])
        if not domains and not entities:
            raise ConfigurationError("Choose at least one Home Assistant domain or entity to monitor.")
        if any(not re.fullmatch(r"[a-z0-9_]+", item) for item in domains):
            raise ConfigurationError("Use valid Home Assistant domains in watch_domains.")
        if any(not re.fullmatch(r"[a-z_][a-z0-9_]*\.[a-z0-9_]+", item) for item in entities):
            raise ConfigurationError("Use valid entity IDs in watch_entities.")
        extra = obj(ha_platform, "extra")
        extra["url"] = NATIVE_HA_URL
        extra["watch_domains"] = domains
        extra["watch_entities"] = entities
        extra["watch_all"] = False
    if native_ha:
        enable_native_cli_toolset(config)
        messages.append("Hermes native Home Assistant tools: configured.")
    else:
        remove_native_cli_toolset(config)
        messages.append("Hermes native Home Assistant tools: disabled.")

    desktop = bool(opt(ui_settings, "desktop_enabled", False))
    mode = opt(ui_settings, "desktop_auth", "basic")
    public = opt(ui_settings, "desktop_public_url")
    # Clear add-on-managed auth secrets when switching modes.
    for name in ("HERMES_DASHBOARD_BASIC_AUTH_USERNAME",
                 "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD",
                 "HERMES_DASHBOARD_SESSION_TOKEN",
                 "HERMES_DASHBOARD_OAUTH_CLIENT_ID",
                 "HERMES_DASHBOARD_OIDC_ISSUER",
                 "HERMES_DASHBOARD_OIDC_CLIENT_ID"):
        env[name] = None
    if desktop:
        if mode not in ("basic", "token", "nous", "oidc"):
            raise ConfigurationError("Invalid desktop_auth.")
        if not public:
            raise ConfigurationError("desktop_public_url is required when Desktop is enabled.")
        public = validate_url(public, "desktop_public_url", https=mode in ("nous", "oidc"), root=True)
        if mode == "basic":
            username = opt(ui_settings, "desktop_username", "hermes")
            if not username or any(c in username for c in "\r\n\0"):
                raise ConfigurationError("Invalid desktop_username.")
            env["HERMES_DASHBOARD_BASIC_AUTH_USERNAME"] = username
            env["HERMES_DASHBOARD_BASIC_AUTH_PASSWORD"] = require_secret(opt(ui_settings, "desktop_password"), "desktop_password", 16)
            messages.append("Basic auth: isolated LAN/VPN only; never expose it to the internet.")
        elif mode == "token":
            env["HERMES_DASHBOARD_SESSION_TOKEN"] = require_secret(opt(ui_settings, "desktop_session_token"), "desktop_session_token")
        elif mode == "nous":
            client = opt(ui_settings, "nous_oauth_client_id")
            if not client:
                raise ConfigurationError("nous_oauth_client_id is required for nous mode.")
            env["HERMES_DASHBOARD_OAUTH_CLIENT_ID"] = client
        else:
            env["HERMES_DASHBOARD_OIDC_ISSUER"] = validate_url(opt(ui_settings, "oidc_issuer"), "oidc_issuer", https=True)
            client = opt(ui_settings, "oidc_client_id")
            if not client:
                raise ConfigurationError("oidc_client_id is required.")
            env["HERMES_DASHBOARD_OIDC_CLIENT_ID"] = client

    obj(config, "webapp").update(enabled=desktop, host="0.0.0.0" if desktop else "127.0.0.1",
                                  port=9120, public_url=public if desktop else "", isolate_listener=False)
    obj(config, "dashboard")["trusted_proxies"] = validate_proxies(opt(ui_settings, "trusted_proxies", []))
    messages.append("Desktop: internal port 9120 enabled." if desktop else "Desktop: disabled.")

    api = bool(opt(ui_settings, "api_enabled", False))
    env.update(API_SERVER_ENABLED="true" if api else "false", API_SERVER_PORT="8642",
               API_SERVER_HOST="0.0.0.0" if api else "127.0.0.1",
               API_SERVER_KEY=require_secret(opt(ui_settings, "api_key"), "api_key") if api else None)
    # Also set YAML so disabling the API overrides previous settings.
    obj(obj(config, "gateway"), "api_server").update(enabled=api, port=8642,
        host="0.0.0.0" if api else "127.0.0.1")
    messages.append("API: internal port 8642 enabled." if api else "API: disabled.")

    provider = opt(ui_settings, "model_provider")
    name = opt(ui_settings, "model_name")
    base = opt(ui_settings, "model_base_url")
    key = opt(ui_settings, "model_api_key")
    if provider:
        if provider not in MODEL_KEYS or not name:
            raise ConfigurationError("Provide a valid model_provider and model_name.")
        if provider == "custom" and not base:
            raise ConfigurationError("model_base_url is required for custom.")
        if isinstance(config.get("model"), str):
            config["model"] = {"default": config["model"]}
        model = obj(config, "model")
        model.update(provider=provider, default=name)
        if provider == "custom":
            # A dedicated key prevents accidentally reusing the OpenAI key on
            # a different host. Hermes supports named OpenAI-compatible providers.
            model["provider"] = "ha-addon-custom"
            custom = obj(obj(config, "providers"), "ha-addon-custom")
            custom.update(api=validate_url(base, "model_base_url"),
                          key_env=MODEL_KEYS[provider], transport="chat_completions",
                          default_model=name)
        if base:
            model["base_url"] = validate_url(base, "model_base_url")
        else:
            model.pop("base_url", None)
        if key:
            env[MODEL_KEYS[provider]] = require_secret(key, "model_api_key", 1)
        messages.append("Model configured using add-on options.")
    elif name or base or key:
        raise ConfigurationError("Select model_provider when setting other model options.")
    return config, env, messages


def atomic_yaml(path, config):
    # Do not truncate a previous configuration on interruption.
    fd, temp = tempfile.mkstemp(prefix=".ha-hermes-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            yaml.safe_dump(config, stream, sort_keys=False, allow_unicode=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def apply_env(path, changes):
    path.touch(mode=0o600, exist_ok=True)
    for name, value in changes.items():
        if value is None:
            # dotenv emits warnings for absent keys, avoid unnecessary calls.
            from dotenv import dotenv_values
            if name in dotenv_values(path):
                unset_key(path, name)
        else:
            set_key(path, name, value, quote_mode="always")
    path.chmod(0o600)


def main(data=DATA):
    options_path = data / "options.json"
    if not options_path.is_file():
        raise ConfigurationError("options.json not found in the /opt/data volume.")
    options = json.loads(options_path.read_text(encoding="utf-8"))
    path = data / "config.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    if config is None:
        config = {}
    if not isinstance(config, dict):
        raise ConfigurationError("config.yaml must be a YAML object.")
    ui_settings_path = data / UI_SETTINGS_FILE
    if ui_settings_path.exists():
        existing = json.loads(ui_settings_path.read_text(encoding="utf-8"))
        if not isinstance(existing, dict):
            raise ConfigurationError(f"{UI_SETTINGS_FILE} must be a JSON object.")
        if "mcp_enabled" not in existing:
            options, unresolved = migrate_legacy_options(data, options, config)
            existing["legacy_cleanup_pending"] = True
            existing["migration_unresolved"] = unresolved
            save_ui_settings(data, existing)
    ui_settings = load_ui_settings(data, options)
    switch = options.get("reconfigure", False)
    if not isinstance(switch, bool):
        raise ConfigurationError("reconfigure must be true or false.")
    if switch != ui_settings["reconfigure_seen"]:
        ui_settings["setup_complete"] = False
        ui_settings["reconfigure_seen"] = switch
    if ui_settings["migration_unresolved"]:
        ui_settings["setup_complete"] = False
    save_ui_settings(data, ui_settings)
    active_settings = dict(ui_settings)
    if "api_key" in ui_settings["migration_unresolved"] and active_settings["api_enabled"]:
        active_settings["api_enabled"] = False
        print("[ha-hermes] Warning: API disabled until its credential is re-entered or cleared.", file=sys.stderr, flush=True)
    config, env, messages = configure(options, config, active_settings, os.environ.get("SUPERVISOR_TOKEN"))
    apply_env(data / ".env", env)
    atomic_yaml(path, config)
    (data / RESTART_PENDING_FILE).unlink(missing_ok=True)
    if ui_settings["legacy_cleanup_pending"] and not ui_settings["migration_unresolved"]:
        try:
            cleanup_legacy_options()
        except ConfigurationError as exc:
            print(f"[ha-hermes] Warning: {exc} Will retry at startup.", file=sys.stderr, flush=True)
        else:
            ui_settings["legacy_cleanup_pending"] = False
            save_ui_settings(data, ui_settings)
    for message in messages:
        print("[ha-hermes]", message, flush=True)


if __name__ == "__main__":
    try:
        main()
    except ConfigurationError as exc:
        print(f"[ha-hermes] Error: {exc}", file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        # Do not print YAML or option values containing credentials.
        print(f"[ha-hermes] Failed to prepare configuration: {type(exc).__name__}", file=sys.stderr)
        sys.exit(1)
