# Hermes Agent for Home Assistant

Unofficial community add-on. Packages the official `nousresearch/hermes-agent:1.1.2` Docker image. Supports Home Assistant OS on amd64 and aarch64. Does not install a local LLM.

## Initial setup

1. In Home Assistant, go to Settings > System > AI and enable Model Context Protocol (MCP Server). In earlier versions, add the integration under Devices & services.
2. Expose only the entities you want to Assist. The default endpoint is `http://homeassistant:8123/api/mcp/assist` (recent Home Assistant versions; device-control tools only). If your system does not provide the individual URL, use `http://homeassistant:8123/api/mcp` and limit the toolsets in the integration configuration. If Core requires HTTPS, provide a valid HTTPS URL that your container can resolve.
3. Create a long-lived access token under Profile > Security in Home Assistant, ideally for a dedicated user with the minimum required permissions. Paste it into `mcp_token`. The add-on prepares the MCP configuration, but cannot create the integration or issue the credential for you.
4. Configure a provider/model in Hermes Desktop after enabling access, or fill in the model options below.
5. Save, install/start, or restart. Check the logs and run a test such as "List the entities available in Home Assistant". If the token is missing, only MCP remains disabled. Hermes attempts to connect to MCP at runtime.

## Options

| Option | Effect |
|---|---|
| mcp_enabled | Enables MCP when a token is available. |
| mcp_url | Full URL of the MCP endpoint (Streamable HTTP). |
| mcp_token | Home Assistant long-lived access token. |
| desktop_enabled | Enables the Webapp used by the Hermes Desktop client. |
| desktop_auth | basic, token, nous, or oidc. |
| desktop_public_url | The actual URL used by Desktop, including the port if it is non-default; no path prefix. |
| desktop_username / desktop_password | Basic login; password must be at least 16 characters. Isolated LAN/VPN only. |
| desktop_session_token | Token for token mode; at least 24 characters (64 hex characters recommended). |
| nous_oauth_client_id | Nous Portal Client ID previously registered for the actual public URL. |
| oidc_issuer / oidc_client_id | Your own HTTPS OIDC IdP (public PKCE client, callback `<URL>/auth/callback`). |
| trusted_proxies | List of trusted IPs/CIDRs that terminate TLS, not the entire LAN. |
| api_enabled / api_key | Enables the optional API with a key of at least 24 characters. |
| model_provider / model_name | Optional: openrouter, anthropic, gemini, openai-api, or custom + model ID. |
| model_base_url | Required for custom; for example, an OpenAI-compatible endpoint with /v1. |
| model_api_key | Key for the selected provider (for a local custom endpoint without authentication, use a test value such as local-no-auth); stored in the persistent .env file. |

If you prefer to configure the provider in Desktop, leave all model options blank/absent. Model options that are set override these fields on restart. A provider key already saved in Hermes is preserved when the field is absent; to revoke/clear it, use Hermes provider management and the provider dashboard. Never share backups or secrets. The options.json file and .env are stored in the add-on's private volume — password fields hide the value in the UI, but do not encrypt it at rest. Hermes itself can access this data.

## Hermes Desktop (isolated LAN or VPN)

In the add-on's Configuration tab:

- desktop_enabled: true
- desktop_auth: basic
- desktop_public_url: http://HOME_ASSISTANT_IP:9120
- desktop_username: hermes
- desktop_password: long, unique password, at least 16 characters.

In the **Network** section, set the host port to 9120/tcp (disabled by default). If you choose a different port, use the actual public port in the URL. Save and restart.

In an up-to-date Hermes Desktop client, open Settings > Machines > Add machine / Remote machine, enter the URL, and authenticate.

**HTTP without TLS does not protect credentials in transit.** Use this mode only on an isolated network or trusted VPN. Do not forward the router port. Using HTTPS internally is also recommended.

Token mode: generate a strong secret (for example, `openssl rand -hex 32`), choose token, and fill in desktop_session_token. On Linux, launch Desktop with:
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

The Supervisor's private data directory is mounted at /opt/data, the location expected by the official image. Sessions, memory, .env, models, and settings are persisted and included in add-on backups. On each startup, only fields managed by the options are updated; other MCP entries are preserved. We do not mount the Docker socket or enable privileged mode, host access, or host_network.

MCP grants the agent the permissions associated with the token. The /api/mcp/assist endpoint restricts access to exposed devices, but allows actions; if you need read-only access, configure the main HA endpoint in read-only mode. Avoid exposing locks, gates, and other sensitive devices. Hermes can use terminal tools inside the container, and data sent to the LLM provider may leave your local network.

## Troubleshooting

- MCP 401: check the token and permissions; 404: confirm the URL and that MCP Server is enabled. Use the main URL in versions without /assist.
- Desktop cannot connect: check desktop_enabled, the public URL, port mapping, client version, logs, authentication, and certificate/proxy.
- Webapp 403: check the public URL and trusted_proxies; do not disable origin validation.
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
- https://www.home-assistant.io/integrations/mcp_server/
- https://contributors.home-assistant.io/apps/reference/configuration/
