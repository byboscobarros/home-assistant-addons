# Hermes Agent for Home Assistant

Unofficial community add-on. Packages the official `nousresearch/hermes-agent:v1.1.2` Docker image. Supports Home Assistant OS on amd64 and aarch64. Does not install a local LLM.

## Initial setup

1. In Home Assistant, go to Settings > System > AI and enable Model Context Protocol (MCP Server). In earlier versions, add the integration under Devices & services.
2. Expose only the entities you want to Assist. The default endpoint is `http://homeassistant:8123/api/mcp/assist` (recent Home Assistant versions; device-control tools only). If your system does not provide the individual URL, use `http://homeassistant:8123/api/mcp` and limit the toolsets in the integration configuration. If Core requires HTTPS, provide a valid HTTPS URL that your container can resolve.
3. By default, the add-on authenticates MCP using the Supervisor token through its internal Home Assistant proxy. Alternatively, create a long-lived access token under Profile > Security, ideally for a dedicated user with minimum permissions, and enter it in `mcp_token`. A custom `mcp_url` requires its own token; without one, MCP remains inactive and the add-on logs an explanation. The add-on cannot install or enable the MCP Server integration for you.
4. Configure a provider/model in Hermes Desktop after enabling access, or fill in the model options below.
5. Save, install/start, or restart. Check the logs and run a test such as "List the entities available in Home Assistant". Hermes attempts to connect to MCP at runtime.

## Options

| Option | Effect |
|---|---|
| mcp_enabled | Enables MCP. |
| mcp_url | Full URL of the MCP endpoint (Streamable HTTP). |
| mcp_token | Optional Home Assistant long-lived access token for MCP; required for a custom URL. |
| api_enabled / api_key | Enables the optional API with a key of at least 24 characters. |
| model_provider / model_name | Optional: openrouter, anthropic, gemini, openai-api, or custom + model ID. |
| model_base_url | Required for custom; for example, an OpenAI-compatible endpoint with /v1. |
| model_api_key | Key for the selected provider (for a local custom endpoint without authentication, use a test value such as local-no-auth); stored in the persistent .env file. |

Desktop authentication and the native Home Assistant integration are configured through the add-on's **Open Web UI** button. Desktop authentication fields appear only after enabling Hermes Desktop. The standard Configuration tab retains the MCP, API, and model options.

If you prefer to configure the provider in Desktop, leave all model options blank/absent. Model options that are set override these fields on restart. A provider key already saved in Hermes is preserved when the field is absent; to revoke/clear it, use Hermes provider management and the provider dashboard. Never share backups or secrets. The options.json file and .env are stored in the add-on's private volume — password fields hide the value in the UI, but do not encrypt it at rest. Hermes itself can access this data.

## Hermes CLI in the sidebar

The add-on's **Hermes Agent** sidebar panel is managed by Home Assistant, remains visible to administrators, and is administrator-only. In **Open Web UI**, enable **Hermes CLI** and save to open Hermes' interactive `--tui` terminal automatically. Use the browser's back button to return to settings. An **Open Hermes CLI** link is also available. Only one browser session can connect at a time. Disabling the option blocks new terminal connections; restart the add-on to stop an already running CLI process. Saving integration or Desktop changes automatically restarts the add-on and ends active sessions. If restarting fails, check the displayed error and save again to retry.

The terminal starts only the Hermes CLI, not a general shell. The CLI can still use Hermes' configured agent tools, including its terminal tool. Access is routed through Home Assistant ingress; the terminal service itself listens only on loopback and is not published as a host port.

## Native Hermes Home Assistant integration

The add-on configures Hermes' official [`homeassistant` catalog plugin](https://hermesagent.com/docs/user-guide/messaging/homeassistant) in addition to MCP. When enabled in **Open Web UI**, it automatically connects through the Supervisor's Home Assistant proxy using the Supervisor token; no Home Assistant URL or separate token is needed. The add-on prepares the plugin before the gateway and CLI start. The first installation requires internet access. If preparation fails, check the add-on logs and restart after resolving the error. The plugin provides native device tools, including entity lookup, state lookup, service discovery, and service calls.

**The Supervisor token grants administrator access to Home Assistant**, including capabilities beyond device control. It is used by the native integration and, unless `mcp_token` is provided, by MCP through the local proxy. The native tools are not limited to entities exposed to Assist through MCP. Disable the native integration if this access is not appropriate, and supply a restricted token for MCP; the Supervisor token is available to the add-on while `homeassistant_api` is enabled. Protect the add-on and its backups as administrator credentials.

Automatic state-change monitoring is off by default. To enable it, open **Open Web UI**, turn on **Monitor Home Assistant state changes**, and select one or more discovered domains. Hermes receives matching changes through its gateway after the automatic restart. Domain selections filter events only; they do not restrict native tools. Existing individual entity filters are preserved and can be removed in the UI. The `platforms.homeassistant.enabled` setting controls event monitoring, not availability of the native tools.

## Hermes Desktop (isolated LAN or VPN)

Open the add-on's **Open Web UI** page and enable Hermes Desktop. Authentication settings appear only while it is enabled. For an isolated LAN or VPN, use:

- Authentication: username and password (basic)
- Desktop public URL: `http://HOME_ASSISTANT_IP:9120`
- Username: `hermes`
- Password: long, unique password, at least 16 characters

In the **Network** section, set the host port to 9120/tcp (disabled by default). If you choose a different port, use the actual public port in the URL. Save in Open Web UI; integration and Desktop changes restart the add-on automatically.

In an up-to-date Hermes Desktop client, open Settings > Machines > Add machine / Remote machine, enter the URL, and authenticate.

**HTTP without TLS does not protect credentials in transit.** Use this mode only on an isolated network or trusted VPN. Do not forward the router port. Using HTTPS internally is also recommended.

Token mode: generate a strong secret (for example, `openssl rand -hex 32`) and enter it in the Session token field. On Linux, launch Desktop with:
```sh
HERMES_DESKTOP_REMOTE_URL=https://hermes.your-domain.example \
HERMES_DESKTOP_REMOTE_TOKEN='YOUR_TOKEN' hermes-desktop
```
The executable name depends on the installation (for example, AppImage). This method uses the client's official environment variables. Do not paste secrets into shell history or public scripts; inject them through a private mechanism.

## Access through an HTTPS reverse proxy

For an environment using Caddy, configure it as follows (example):

```caddy
hermes.intra.example.com {
    reverse_proxy HOME_ASSISTANT_IP:9120
}
```

Caddy must be able to reach the host port enabled for the add-on. Restrict access to port 9120 in the firewall to the proxy's IP or the VPN; do not expose the HTTP port directly to the internet.

Set desktop_public_url to the actual HTTPS URL and trusted_proxies to only the proxy IP/CIDR as seen by the container. Use previously registered Nous Portal OAuth authentication or OIDC. The add-on does not automatically register OAuth clients: for Nous, provide a client ID registered for the callback URL; for OIDC (for example, Keycloak), register a public client with PKCE and the exact callback URL. Do not use basic authentication on the internet. The proxy forwards HTTP and WebSocket traffic.

## Optional API (not required for Desktop)

Enable api_enabled, provide a strong key, and map 8642/tcp under Network. The API allows agent actions and tools, not just inference. Restrict it to a trusted network or use HTTPS with a proxy. Test without performing an action:

```sh
curl -H "Authorization: Bearer $HERMES_API_KEY" \
  http://HOME_ASSISTANT_IP:8642/v1/models
```

Do not reuse the Desktop password or Home Assistant token as the API key.

## Persistence and security

The Supervisor's private data directory is mounted at /opt/data, the location expected by the official image. Sessions, memory, .env, models, and settings are persisted and included in add-on backups. Desktop and CLI settings from Open Web UI are stored in a private file in this volume. On each startup, only fields managed by the add-on are updated; other MCP entries are preserved. The configuration UI accepts connections only from the Home Assistant ingress proxy. The CLI terminal is available only through the ingress proxy and is not published as a host port. We do not mount the Docker socket or enable privileged mode, host access, or host_network.

MCP grants the agent the permissions associated with the token. The /api/mcp/assist endpoint restricts access to exposed devices, but allows actions; if you need read-only access, configure the main HA endpoint in read-only mode. Avoid exposing locks, gates, and other sensitive devices. Hermes can use terminal tools inside the container, and data sent to the LLM provider may leave your local network.

## Troubleshooting

- MCP 401: check the token and permissions; 404: confirm the URL and that MCP Server is enabled. Use the main URL in versions without /assist.
- Desktop cannot connect: check desktop_enabled, the public URL, port mapping, client version, logs, authentication, and certificate/proxy.
- Webapp 403: check the public URL and trusted_proxies; do not disable origin validation.
- Configuration page unavailable: open the add-on through Home Assistant's **Open Web UI** button; the page is available through ingress and is not published as a host port.
- Hermes CLI unavailable: enable **Hermes CLI** in **Open Web UI** and reload the page; the add-on logs show terminal service startup errors.
- Native Home Assistant tools or domains missing: ensure the native integration is enabled in **Open Web UI**, and check the add-on logs for Supervisor, plugin installation, or connection errors.
- No model: configure the provider/model and credentials through Desktop or the add-on options.
- Build failure: confirm that the official 1.1.2 image is available for your architecture. The image is large and may require several GB of disk space.
- No port access: the option enables the internal service, but you must also publish the port in the Network section.
- If you disable a service, also remove its mapping under Network.

## References

- https://hermesagent.com/docs/user-guide/docker
- https://hermesagent.com/docs/user-guide/desktop
- https://hermesagent.com/docs/user-guide/features/webapp-auth
- https://hermesagent.com/docs/reference/environment-variables
- https://hermesagent.com/docs/user-guide/features/api-server
- https://hermesagent.com/docs/user-guide/messaging/homeassistant
- https://www.home-assistant.io/integrations/mcp_server/
- https://github.com/tsl0922/ttyd
- https://contributors.home-assistant.io/apps/reference/configuration/
