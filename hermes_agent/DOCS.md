# Hermes Agent for Home Assistant

Unofficial community add-on. Packages the official `nousresearch/hermes-agent:v1.1.2` Docker image. Supports Home Assistant OS on amd64 and aarch64. Does not install a local LLM.

## Initial setup

1. Install and start the add-on. Use Home Assistant's **Open Web UI** button or enable its sidebar entry and open it.
2. On the first visit, configure integrations and optionally a model provider, API, and Desktop. The native Home Assistant integration is enabled by default; MCP is disabled.
3. Save. The add-on restarts if needed, waits for the gateway, and opens the CLI. Later visits go directly to the CLI.
4. Configure a model in the setup page or in Hermes itself. Test with a request such as "List the entities available in Home Assistant".

To change settings later, select the settings gear above the CLI. Alternatively, change the **Reconfigure Hermes** switch on the Home Assistant Configuration tab, save, and open the app. Change the switch in either direction each time; Home Assistant does not support a custom button or automatic redirect on that tab.

## Home Assistant MCP

To use MCP, first enable Model Context Protocol (MCP Server) in Home Assistant under Settings > System > AI. In earlier versions, add the integration under Devices & services. The add-on cannot install or enable this integration for you.

Expose only the entities you want to Assist. The setup page defaults to `http://homeassistant:8123/api/mcp/assist` (recent Home Assistant versions; device-control tools only). If unavailable, use `http://homeassistant:8123/api/mcp` and limit the integration's toolsets.

The default endpoints authenticate with the administrator Supervisor token through the internal proxy. Alternatively, provide a Home Assistant long-lived access token, ideally for a dedicated user with minimum permissions. A custom MCP URL requires its own token. Disabling MCP removes the add-on's Home Assistant MCP entry and environment credential from Hermes; other MCP servers are preserved. A supplied token remains in the private add-on settings for re-enabling, unless explicitly removed in the setup page.

## Model and API options

The setup page can configure a model provider, model ID, optional base URL, and provider key. A custom provider requires a base URL; for a local endpoint without authentication, use a test key such as `local-no-auth`. Leave the provider blank to manage the model in Hermes; an existing model configuration is not erased. Model options set here override the corresponding Hermes settings on restart. A provider key already saved in Hermes is preserved when the field is absent; revoke or clear it using Hermes provider management and the provider dashboard.

The optional API requires a key of at least 24 characters. The setup page also contains Desktop authentication settings, which appear only after enabling Hermes Desktop. Never share backups or secrets. The private settings file and `.env` are stored in the add-on's private volume — password fields hide values in the UI but do not encrypt them at rest. Hermes itself can access this data.

## Hermes CLI in the sidebar

The add-on's **Hermes Agent** sidebar panel is managed by Home Assistant and is administrator-only. Use Home Assistant's sidebar setting to show or hide it. Once setup is complete, opening the app displays Hermes' interactive `--tui` terminal. Only one terminal session can connect at a time. Saving integration, model, API, or Desktop changes automatically restarts the add-on and ends active sessions. If restarting fails, check the displayed error and save again to retry.

The terminal starts only the Hermes CLI, not a general shell. The CLI can still use Hermes' configured agent tools, including its terminal tool. Access is routed through Home Assistant ingress; the terminal service itself listens only on loopback and is not published as a host port.

## Native Home Assistant integration

The add-on configures Hermes' official [`homeassistant` catalog plugin](https://hermesagent.com/docs/user-guide/messaging/homeassistant) independently of MCP. When enabled in the setup page, it automatically connects through the Supervisor's Home Assistant proxy using the Supervisor token; no Home Assistant URL or separate token is needed. The add-on prepares the plugin before the gateway and CLI start. The first installation requires internet access. If preparation fails, check the add-on logs and restart after resolving the error. The plugin provides native device tools, including entity lookup, state lookup, service discovery, and service calls. Disabling it removes its Hermes platform and CLI toolset configuration, clears its environment credentials, and disables the plugin.

**The Supervisor token grants administrator access to Home Assistant**, including capabilities beyond device control. It is used by the native integration and, unless `mcp_token` is provided, by MCP through the local proxy. The native tools are not limited to entities exposed to Assist through MCP. Disable the native integration if this access is not appropriate, and supply a restricted token for MCP; the Supervisor token is available to the add-on while `homeassistant_api` is enabled. Protect the add-on and its backups as administrator credentials.

Automatic state-change monitoring is off by default. To enable it, open **Open Web UI**, turn on **Monitor Home Assistant state changes**, and select one or more discovered domains. Hermes receives matching changes through its gateway after the automatic restart. Domain selections filter events only; they do not restrict native tools. Existing individual entity filters are preserved and can be removed in the UI. The `platforms.homeassistant.enabled` setting controls event monitoring, not availability of the native tools.

## Hermes Desktop (isolated LAN or VPN)

Open the add-on's **Open Web UI** page and enable Hermes Desktop. Authentication settings appear only while it is enabled. For an isolated LAN or VPN, use:

- Authentication: username and password (basic)
- Desktop public URL: `http://HOME_ASSISTANT_IP:9120`
- Username: `hermes`
- Password: long, unique password, at least 16 characters

In the add-on's **Configuration > Network** section, enable **Show disabled ports** and set the host port for 9120/tcp to 9120 (disabled by default). Save the network settings. If you choose a different port, use the actual host port in the Desktop public URL and client. A URL without the Desktop port normally points to a different service unless a reverse proxy is configured. Save in Open Web UI; integration and Desktop changes restart the add-on automatically.

In an up-to-date Hermes Desktop client, open Settings > Machines > Add machine / Remote machine, enter the URL, and authenticate.

**HTTP without TLS does not protect passwords or session tokens in transit.** Publishing a port can expose it on all host interfaces, not just the LAN. Use this mode only on an isolated network or trusted VPN. Do not forward the router port. Using HTTPS internally is also recommended.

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

Enable the API in the setup page, provide a strong key, and map 8642/tcp under Network. The API allows agent actions and tools, not just inference. Restrict it to a trusted network or use HTTPS with a proxy. Test without performing an action:

```sh
curl -H "Authorization: Bearer $HERMES_API_KEY" \
  http://HOME_ASSISTANT_IP:8642/v1/models
```

Do not reuse the Desktop password or Home Assistant token as the API key.

## Persistence and security

The Supervisor's private data directory is mounted at /opt/data, the location expected by the official image. Sessions, memory, .env, models, and settings are persisted and included in add-on backups. Setup settings are stored in a private file in this volume. Existing Supervisor options are migrated on upgrade; the add-on removes the migrated options from the Supervisor after saving them. On each startup, only fields managed by the add-on are updated; other MCP entries are preserved. The configuration UI accepts connections only from the Home Assistant ingress proxy. The CLI terminal is available only through the ingress proxy and is not published as a host port. We do not mount the Docker socket or enable privileged mode, host access, or host_network.

If a previous option used a `!secret` reference and its resolved credential is not available in the existing `.env` file, the setup page asks you to re-enter or clear it. An affected API remains disabled until then, and the previous Supervisor options are retained until migration is complete.

MCP grants the agent the permissions associated with the token. The /api/mcp/assist endpoint restricts access to exposed devices, but allows actions; if you need read-only access, configure the main HA endpoint in read-only mode. Avoid exposing locks, gates, and other sensitive devices. Hermes can use terminal tools inside the container, and data sent to the LLM provider may leave your local network.

## Troubleshooting

- MCP 401: check the token and permissions; 404: confirm the URL and that MCP Server is enabled. Use the main URL in versions without /assist.
- Desktop cannot connect: check desktop_enabled, the public URL, port mapping, client version, logs, authentication, and certificate/proxy.
- Webapp 403: check the public URL and trusted_proxies; do not disable origin validation.
- Configuration page unavailable: open the app and select the settings gear, or change the reconfiguration switch in Home Assistant and reopen the app.
- Hermes CLI unavailable: complete setup and reload the page; the add-on logs show terminal service startup errors.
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
